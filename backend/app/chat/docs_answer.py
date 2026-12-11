"""The knowledge-base path: clarify, template, cache, router, retrieval and the grounded answer."""
import logging
import re
from collections.abc import AsyncIterator
from dataclasses import replace as dc_replace

from app.chat.budget import TurnBudget
from app.chat.appkb import with_health_note
from app.guardrails.format import is_yes_no, renumber, drop_stray_verdict
from app.chat.resolve import note_answer
from app.chat.cache import cacheable
from app.chat.prompting import build_answer_messages
from app.chat.router import Intent, route_message
from app.chat.shortcut import SEQUENCE_Q, _ANAPHORA as _ANAPHORA_WORD, try_shortcut
from app.guardrails.output import OutputVerdict, check_output, cited_sources, unsupported_pins
from app.llm.llm_client import LLMError
from app.llm.prompts import (
    YES_NO_HINT, NO_INFO_REPLY, OFF_TOPIC_REPLY, REDIRECT_REPLY, SMALLTALK_FALLBACK, UNSAFE_REPLY,
    UNVERIFIED_PIN_REPLY,
)
from app.rag.compress import compress_hits
from app.rag.embeddings import embed_query

from app.chat.patterns import (
    _chunks, _SECTION_INTENTS, _SPECIFIC, _drop_sentences, _salient, _CLARIFY_STARTS, _CITATION, _GENERIC_ONE, _PLURAL_OR_LIST, _WIRING, _LIST_Q, _DEFINITION, _PIN_IN_TEXT, _COMPLAINT, _SINGULAR_REF,
)
from app.chat.request import Event, Events, Request
from app.chat.model_answer import add_usage, with_note

log = logging.getLogger("grovator.chat")  # NEVER log raw user text


class DocsMixin:
    def _ask_which(self, r: Request) -> Events | None:
        """Ambiguous "it" / "the sensor": ask instead of guessing, 0 LLM tokens."""
        p, sid, state, message, base = r.p, r.sid, r.state, r.message, r.base
        ask = None if r.app_ctx else self._clarify(message, r.mentioned, state.focus, named=bool(r.ents.sensors))
        if not ask:
            return None

        async def reply() -> Events:
            meta = {**base, "intent": Intent.platform_faq.value, "naive_tokens": self._naive(p, state, message)}
            yield {"type": "meta", **meta}
            await self._persist_turn(p, sid, state, message, ask)
            yield self._done(meta, ask, grounded=False, refused_reason="needs_clarification",
                             naive_tokens=meta["naive_tokens"], tokens_total=0)

        return reply()

    def _from_template(self, r: Request) -> Events | None:
        """A plain question of a known shape: answered from the dataset by a template, no model, no search (0 tokens)."""
        p, sid, state, message, base = r.p, r.sid, r.state, r.message, r.base
        canned = self.canned.match(message, r.mentioned, list(state.focus)) if self.canned else None
        if not canned:
            return None

        async def reply() -> Events:
            meta = {**base, "intent": Intent.platform_faq.value, "shortcut": True, "naive_tokens": self._naive(p, state, message)}
            yield {"type": "meta", **meta}
            out = check_output(canned.text, source_text=canned.text, secrets=self._secrets(p))
            for chunk in _chunks(out.text):
                yield {"type": "token", "t": chunk}
            await self._persist_turn(p, sid, state, message, out.text)
            yield self._done(meta, out.text, grounded=True, sources=canned.sources, canned=canned.kind, standalone_query=message,
                             input_tokens=0, output_tokens=0, tokens_total=0, naive_tokens=meta["naive_tokens"])

        return reply()

    async def _answer_from_docs(self, r: Request) -> Events:
        """Cache, router, then retrieval from the knowledge base."""
        p, sid, state, message, base = r.p, r.sid, r.state, r.message, r.base
        mentioned, ents, app_recent, app_ctx, had_history = r.mentioned, r.ents, r.recent, r.app_ctx, r.had_history
        focus = list(state.focus)
        # the answer to "Which sensor do you mean?" is just a name ("for alcohol sensor"): the real question is the one before it
        answers_clarification = bool(mentioned and state.turns and state.turns[-1].assistant.startswith(_CLARIFY_STARTS)
                                     and len(message.split()) <= 5)
        use_cache = self.cache is not None and self.s.enable_semantic_cache
        naive0 = self._naive(p, state, message)  # what a bot without retrieval would send for this message
        version = f"{self.retriever.version}:-"
        qvec: list[float] | None = None
        checked_vec_for: str | None = None

        # L2a: a first message is standalone by definition, so it can be matched before the router runs.
        if use_cache and not had_history:
            qvec = await embed_query(message)
            hit = await self.cache.lookup(p, qvec, version)
            checked_vec_for = message
            if hit:
                base = {**base, "intent": Intent.platform_faq.value}
                yield {"type": "meta", **base}
                async for ev in self._serve_cached(p, sid, state, message, hit, "pre_router", base):
                    yield ev
                return

        # L3: free shortcut for obvious cases, otherwise one small-model call.
        route = (try_shortcut(message, bool(state.turns), state.turns[-1].user if state.turns else "")
                 if self.s.enable_router_shortcut else None)
        if route is None:
            recent = [t.user for t in state.turns[-2:]] if self.s.lazy_summary else [t.user for t in state.turns[-1:]]
            route = await route_message(self.llm, self.s, state.summary, recent, message)
            await self._record(p, route.input_tokens + route.output_tokens, "router")
        base = {"session_id": sid, "intent": route.intent.value, "router_tokens": route.input_tokens + route.output_tokens,
                "shortcut": route.shortcut, "naive_tokens": naive0}
        yield {"type": "meta", **base}

        canned = {Intent.unsafe: (UNSAFE_REPLY, "unsafe"), Intent.off_topic: (OFF_TOPIC_REPLY, "off_topic")}
        if route.intent in canned:
            text, reason = canned[route.intent]
            yield self._done(base, text, grounded=False, refused_reason=reason)
            return
        if route.intent is Intent.general_tech:
            async for ev in self._general(p, sid, state, message, route.query, base):
                yield ev
            return
        if route.intent is Intent.smalltalk:
            # Greetings, thanks and "how are you" are answered by free canned rules (route.shortcut). Anything else the router
            # calls smalltalk ("what do you like to eat?") gets a fixed redirect: a model must never free-write small talk,
            # because it invents a personality ("I love pizza!").
            reply = (route.reply or SMALLTALK_FALLBACK) if route.shortcut else REDIRECT_REPLY
            out = check_output(reply, source_text=reply, secrets=self._secrets(p))  # smalltalk still gets leak/vendor checks
            yield self._done(base, out.text, grounded=False)
            return

        # platform_faq: retrieval always runs on the standalone (rewritten) query.
        # Scope comes from the JWT principal only; the LLM never chooses whose data to fetch.
        glued = route.shortcut and route.query != message
        if self.hw.devices and focus and (mentioned or self._is_about_focus(message)):
            # keep the sensor in every search: a follow-up that does not name it ("what should I do after connecting it?") must still
            # find ITS page, not a similar page of another sensor. (Replaces the free "previous question + message" glue.)
            labels = " and ".join(self.hw.label(k) for k in focus)
            base_q = message if route.shortcut else route.query
            if answers_clarification:
                base_q = f"{state.turns[-1].user} {message}"
            route = dc_replace(route, query=base_q if labels.lower() in base_q.lower() else f"{base_q} ({labels})")
            glued = False
        if app_ctx and not mentioned and self.appkb:
            label = self.appkb.app_label(ents.merge(app_recent))  # "what about the LED?" -> about the pulse oximeter project
            if label and label.lower() not in route.query.lower():
                route = dc_replace(route, query=f"{route.query} ({label})")
        query = route.query
        vec = qvec if (qvec is not None and query == message) else await embed_query(query)
        if use_cache and self.s.cache_followups and checked_vec_for != route.query:  # L2b (opt-in): rewritten follow-ups
            hit = await self.cache.lookup(p, vec, version)
            if hit:
                async for ev in self._serve_cached(p, sid, state, message, hit, "post_router", base):
                    yield ev
                return

        # a free follow-up rewrite glues the previous question on: also search the NEW message on its own
        also = [(message, await embed_query(message))] if glued else None
        pins = _PIN_IN_TEXT.findall(message) if self.hw.devices else []
        if pins:
            # a GPIO the student names ("can I use GPIO21?") must find the page that says what that pin is for (e.g. the I2C interface)
            pin_text = f"{' '.join(pins)} pin function on the gateway"
            also = [*(also or []), (pin_text, await embed_query(pin_text))]
        if self.hw.devices and not mentioned and _LIST_Q.search(message):
            # "which sensors can I connect?": the answer is the gateway overview (every device and interface), not the few device pages
            # that happen to match the words best
            ov = f"About the {self.hw.name}: sensors, actuators and modules the gateway documents; interfaces on the gateway. {message}"
            also = [*(also or []), (ov, await embed_query(ov))]
        asks_order = bool(SEQUENCE_Q.search(message)) and not self.hw.devices  # lesson-order questions only exist with lesson content
        if asks_order:
            # a question about lesson ORDER: also search the learning path / previous-and-next sections, otherwise pages that merely
            # mention the named lesson ("move and turn") crowd the answer out
            seq_text = f"Learning Path lesson order, previous lesson and next lesson: {route.query}"
            also = [*(also or []), (seq_text, await embed_query(seq_text))]
        direct = bool(self.hw.devices and focus and not pins and not asks_order
                      and (mentioned or self._is_about_focus(message)) and not _LIST_Q.search(message))
        reuse, dkey = False, ""
        if direct:
            # the device is known: read ITS guide (best 2 sections per device), do not search the whole knowledge base
            asked = f"{state.turns[-1].user} {message}" if answers_clarification else message
            prefer = [h for rx, h in _SECTION_INTENTS if rx.search(asked)]
            dkey = f"{self.retriever.version}:dev:{'+'.join(focus[:2])}:{'/'.join(prefer[:2])}"
            reuse = use_cache and not _SPECIFIC.search(asked)
            if reuse:
                # the same question about the same device and section, from any student: a verified answer costs 0 tokens
                hit = await self.cache.lookup(p, vec, dkey)
                if hit and _salient(hit.question) == _salient(route.query):
                    async for ev in self._serve_cached(p, sid, state, message, hit, "direct", base):
                        yield ev
                    return
            srcs = [f"devices/{k}" for k in focus[:2]]
            if _DEFINITION.match(message) and not _WIRING.search(message):
                # "what is a buzzer": the concept (glossary) comes with the device guide; the guide alone only says how to wire it
                srcs.append("concepts/glossary")
                prefer = ["About", *prefer]
            res = await self.retriever.retrieve_from(srcs, p, vec, per_source=2, prefer=prefer)
        else:
            res = await self.retriever.retrieve(query, p, k=min(6, self.s.knowledge_top_k + max(0, len(focus) - 1) * 2), vec=vec, also=also)
        naive = self._naive(p, state, message)
        if not res.hits or res.confidence < self.s.min_retrieval_score:
            yield self._done(base, NO_INFO_REPLY, grounded=False, refused_reason="low_confidence",
                             tokens_total=base["router_tokens"], naive_tokens=naive)
            return
        async for ev in self._write_answer(r, base=base, route=route, res=res, also=also, asks_order=asks_order, direct=direct, reuse=reuse,
                                           dkey=dkey, vec=vec, version=version, use_cache=use_cache, naive=naive):
            yield ev

    async def _write_answer(self, r: Request, *, base: dict, route, res, also, asks_order: bool, direct: bool, reuse: bool, dkey: str,
                            vec: list[float], version: str, use_cache: bool, naive: int) -> Events:
        """The model answer from the retrieved text, checked by the guards before anything is sent."""
        p, sid, state, message = r.p, r.sid, r.state, r.message
        ents, had_history = r.ents, r.had_history
        # Sentence-level compression keeps only the best sentences, which truncates a LIST the user asked for in full ("in what
        # order..."): order questions get whole chunks. The token budget in build_context still applies.
        hits = (await compress_hits(res.hits, [res.vec, *(v for _, v in (also or []))], self.s)
                if self.s.enable_compression and not asks_order and not self.hw.devices else res.hits)
        budget = TurnBudget(self.s, spent=base.get("router_tokens", 0))
        messages, used = build_answer_messages(
            # a direct lookup is self-contained: the question carries the device name and the context is that device's guide, so the
            # chat history adds tokens but no information (and leaving it out makes the answer reusable across students)
            summary="" if direct else state.summary, turns=[] if direct else state.turns, hits=hits,
            question=route.query if direct else message,
            total_budget=min(self.s.answer_total_budget, budget.input_room()) if budget.on else self.s.answer_total_budget,
            context_cap=self.s.context_token_budget,
            system_hint=YES_NO_HINT if is_yes_no(message) else "",
        )
        async def generate(msgs):
            return await self._call_model(p, msgs, budget)

        try:
            raw, final = await generate(messages)
        except LLMError as exc:
            log.error("answer_failed cause=%r", exc.__cause__)
            yield {"type": "error", "message": "The assistant is busy right now. Please try again."}
            return
        raw = drop_stray_verdict(message, _CITATION.sub("", raw))  # the model sometimes emits fake citation markers; no "Yes." on a "what is" question
        raw = self._tidy(raw, final, named=self._names_part(message))
        try:
            raw, final = await self._block_guard(raw, final, messages, generate, message, budget)
        except LLMError:
            pass

        # L7: authoritative output check on the full text. Context = what the model was legitimately given.
        source = "\n".join([*(h.text for h in used), message, state.summary,
                            *(f"{t.user} {t.assistant}" for t in state.turns)])
        full_knowledge = "\n".join(h.text for h in res.hits)  # uncompressed: numbers from dropped sentences are still knowledge

        def verdict(text):
            o = check_output(text, source_text=source, secrets=self._secrets(p), min_support=self.s.grounding_min_support,
                             numbers_source=source + "\n" + full_knowledge)
            bad = unsupported_pins(o.text, full_knowledge, message) if (o.action != "replaced" and (self.hw.devices or self.appkb)) else []
            return o, bad

        out, bad_pins = verdict(raw)
        if bad_pins:
            # an invented pin ("e.g. GPIO15") is never shown. One strict retry; if it still invents, a fixed safe reply.
            log.warning("unsupported_pin_retry n=%d", len(bad_pins))
            strict = with_note(messages, "\n\nDo not name any GPIO number that is not written in the CONTEXT. Do not give examples. If a pin is not documented, say so.")
            if budget.can_retry(strict):
                try:
                    raw2, final2 = await generate(strict)
                    final = add_usage(final, final2)
                    out, bad_pins = verdict(_CITATION.sub("", raw2))
                except LLMError:
                    pass
            if bad_pins:   # no room for a retry, or it invented again: drop only the sentences that name the pin
                kept = _drop_sentences(out.text if out.action != "replaced" else raw, bad_pins)
                if kept:
                    out, bad_pins = verdict(kept)
        if bad_pins:
            out = OutputVerdict(UNVERIFIED_PIN_REPLY, "replaced", "unsupported_pin")
        if out.action != "replaced":
            out = OutputVerdict(with_health_note(message, renumber(out.text)), out.action, out.reason)
        for chunk in _chunks(out.text):
            yield {"type": "token", "t": chunk}
        answer = out.text
        blocked = out.action == "replaced"
        sources = [] if blocked else cited_sources(answer, used)
        truncated = bool(final and final.finish_reason == "length")

        if blocked and out.reason in ("ungrounded", "ungrounded_number") and not _COMPLAINT.match(message):
            note_answer(state, message, "")   # the student's question is still what "i didnt ask this" / "yes" refer to; the fixed reply itself is not stored
            await self.sessions.save(p.user_id, sid, state)
        if not blocked:  # never persist a blocked answer into context, summary or cache
            await self._persist_turn(p, sid, state, message, answer)
            if use_cache and not truncated and out.action == "pass" and cacheable(message, answer):
                if direct and reuse:
                    await self.cache.store(p, vec, route.query, answer, sources, dkey)
                elif not direct and not had_history:
                    await self.cache.store(p, vec, route.query, answer, sources, version)
        yield self._done(
            base, answer, grounded=not blocked and not (answer.startswith("I don't have that") and len(re.findall(r"[A-Za-z]+", answer)) < 25),
            refused_reason=out.reason if blocked else None, sources=sources,
            input_tokens=final.input_tokens if final else 0, output_tokens=final.output_tokens if final else 0,
            model=final.model if final else None, truncated=truncated,
            images=(self.appkb.images_for([h.source for h in used[:1]]) if (self.appkb and self.appkb.about_lesson(ents) and not blocked) else []),  # only when the question is about the application
            standalone_query=route.query, naive_tokens=naive,
            tokens_total=base["router_tokens"] + (final.input_tokens + final.output_tokens if final else 0),
        )

    @staticmethod
    def _is_about_focus(message: str) -> bool:
        """Does this message continue the sensor conversation ("what next?", "where does VCC go?"), or change the subject to something
        general ("which sensors can I connect?", "what is I2C?")? Only the first kind gets the sensor's name added to the search."""
        if _LIST_Q.search(message):
            return False
        if _SINGULAR_REF.search(message) or _ANAPHORA_WORD.search(message):
            return True
        if _DEFINITION.match(message) and not _WIRING.search(message):
            return False
        return len(message.split()) <= 9

    def _clarify(self, message: str, mentioned: list[str], focus: list[str], named: bool = False) -> str | None:
        """A question that needs a specific sensor but does not say which, and the chat gives no clue (or two clues)."""
        if (not self.hw.devices and not self.appkb) or mentioned or named:
            return None
        if not focus and _GENERIC_ONE.search(message) and _WIRING.search(message) and not _PLURAL_OR_LIST.search(message):
            examples = self.appkb.example_sensors() if self.appkb else self.hw.examples()   # the names come from the sensor records
            return (f"Which sensor or module do you mean? For example: {', '.join(examples)}. "
                    f"Tell me its name and I'll explain how to connect it" + (f" to the {self.hw.name}." if self.hw.devices else "."))
        if len(focus) > 1 and _SINGULAR_REF.search(message) and _WIRING.search(message):
            names = " or ".join(self.hw.label(k) for k in focus[:3])
            return f"Do you mean the {names}? Tell me which one and I'll continue."
        return None

    async def _serve_cached(self, p, sid, state, message, hit, kind, base) -> AsyncIterator[Event]:
        """A cache hit: 0 LLM tokens. The turn is still recorded so follow-ups keep working."""
        naive = self._naive(p, state, message)
        for chunk in _chunks(hit.answer):
            yield {"type": "token", "t": chunk}
        await self._persist_turn(p, sid, state, message, hit.answer)
        yield self._done(base, hit.answer, grounded=True, sources=hit.sources, cache_hit=kind,
                         standalone_query=hit.question, input_tokens=0, output_tokens=0,
                         tokens_total=0, naive_tokens=naive)
