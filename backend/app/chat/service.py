"""Chat pipeline. One async event generator feeds both /chat and /chat/stream.

L1 input guardrails -> budget -> L2 semantic cache -> L3 router (or free shortcut) ->
L4 retrieval -> L5 compression -> L6 answer -> L7 output guardrails -> L8 post-processing (turn, lazy summary, cache store, usage log).

This file holds the entry point and shared session helpers. routes.py picks the route, docs_answer.py is the knowledge-base path,
model_answer.py writes and checks model answers, projects.py builds guides, patterns.py holds the question patterns.
"""
import asyncio
import logging
from pathlib import Path
import re
import time
import uuid
from collections.abc import AsyncIterator
from typing import Any

from app.chat.appkb import AppAnswer, AppKB, Entities, with_health_note
from app.chat.splitter import split_questions, strip_greeting
from app.guardrails.format import teacher_pointer, mentions_wiring
from app.chat.flow import normalize_typos, refers_to_answer, update_activity
from app.chat.resolve import MORE_ABOUT_ALL, build_input, needs_model, note_answer, parse_question, resolve
from app.guardrails.safety import safety_warnings
from app.chat.canned import CannedAnswers
from app.chat.cache import SemanticCache
from app.chat.router import Intent
from app.content.catalog import ContentCatalog
from app.config import Settings
from app.core.abuse import TokenBudget
from app.core.auth import Principal
from app.core.usage import UsageTracker
from app.guardrails.input import check_input
from app.guardrails.output import check_output
from app.llm.llm_client import LLMClient
from app.llm.prompts import (
    RESOLVE_SYSTEM, ANSWER_SYSTEM, BUDGET_REPLY, REWRITE_SYSTEM, SUMMARY_SYSTEM, UNSAFE_REPLY,
)
from app.memory.session import MAX_TURNS, SESSION_ID_RE, SessionState, SessionStore, Turn, fold_summary
from app.rag.hardware import hardware_index
from app.rag.retriever import HybridRetriever
from app.rag.tokens import count_tokens, truncate_tokens

from app.chat.patterns import (
    _chunks, _gist, _IDEAS, _PROBLEM, _INSIST, _COMPLAINT, SORRY_REPLY, _PARTS_FIRST, _IDEAS_FOR, INSIST_TAIL, _FOLLOW_SENSOR_Q, _SINGULAR_REF,
)
from app.chat.patterns import _ALL_STEPS, _salient, is_deflection  # noqa: F401 - tests import these from here
from app.chat.request import Event, Request
from app.chat.docs_answer import DocsMixin
from app.chat.model_answer import ModelAnswerMixin
from app.chat.projects import ProjectsMixin
from app.chat.routes import RoutesMixin

log = logging.getLogger("grovator.chat")  # NEVER log raw user text


class ChatService(RoutesMixin, DocsMixin, ModelAnswerMixin, ProjectsMixin):
    def __init__(
        self, llm: LLMClient, retriever: HybridRetriever, sessions: SessionStore, settings: Settings,
        budget: TokenBudget | None = None, cache: SemanticCache | None = None,
        tracker: UsageTracker | None = None, catalog: ContentCatalog | None = None,
    ) -> None:
        self.llm, self.retriever, self.sessions, self.s = llm, retriever, sessions, settings
        self.budget, self.cache, self.tracker = budget, cache, tracker
        self.catalog = catalog
        self.hw = hardware_index(settings.knowledge_dir)  # the gateway dataset: device names -> keys (inert if none)
        self.canned = CannedAnswers(self.hw) if (self.hw.devices and settings.enable_canned) else None
        self.appkb: AppKB | None = None
        self.app_text = ""
        if settings.app_knowledge_dir:  # application assistant: structured answers from backend/knowledge/ (fails loudly if invalid)
            from knowledge.loader import validate
            from knowledge.render import render_all

            kb = validate(Path(settings.app_knowledge_dir))
            self.appkb = AppKB(kb)
            self.app_text = "\n".join(sec.text for sec in render_all(kb))  # what counts as "documented" for the pin guard
        self._pending: set[asyncio.Task] = set()

    async def drain(self) -> None:
        """Wait for background post-processing (used by tests and on shutdown)."""
        if self._pending:
            await asyncio.gather(*self._pending, return_exceptions=True)

    def _spawn(self, coro) -> None:
        task = asyncio.create_task(coro)
        self._pending.add(task)
        task.add_done_callback(self._pending.discard)

    async def _record(self, p: Principal, tokens: int, component: str = "other") -> None:
        if self.budget:
            await self.budget.record(p, tokens)
        if self.tracker:
            await self.tracker.tokens(p, component, tokens)

    @staticmethod
    def _done(base: dict, text: str, **extra: Any) -> Event:
        extra.setdefault("tokens_total", base.get("router_tokens", 0) + extra.get("input_tokens", 0) + extra.get("output_tokens", 0))
        return {"type": "done", "answer": text, "naive_tokens": 0, **base, "sources": [], **extra}

    # ------------------------------------------------------------------ entry point (adds timing + usage log)
    async def events(self, p: Principal, message: str, session_id: str | None, page: str | None = None) -> AsyncIterator[Event]:
        t0 = time.perf_counter()
        rid = uuid.uuid4().hex
        key = await self._reuse_key(p, message, session_id)   # a repeat of an earlier question of THIS session
        src = self._run(p, message, session_id)   # `page` is accepted and ignored (D102)
        if key:
            state = await self.sessions.get(p.user_id, session_id)
            if key in state.answers:
                src = self._serve_reuse(p, session_id, state, message, state.answers[key])
        async for ev in src:
            if key and ev["type"] == "done":
                await self._remember_answer(p, session_id, key, ev)
            if ev["type"] == "done":
                if not self.s.show_safety_warnings or ev.get("refused_reason"):
                    ev["warnings"] = []
                elif "warnings" not in ev:
                    ev["warnings"] = self._safety(message, ev)
            if ev["type"] in ("done", "error"):
                ev["latency_ms"] = int((time.perf_counter() - t0) * 1000)
                ev["request_id"] = rid
                if self.tracker:
                    rec = dict(ev) if ev["type"] == "done" else {"intent": "error", "refused_reason": "llm_error",
                                                                  "latency_ms": ev["latency_ms"]}
                    try:
                        rec["request_id"] = rid
                        await self.tracker.request(p, rec)
                        await self.tracker.remember_request(p, rid, rec)
                    except Exception as exc:  # noqa: BLE001 - observability must never break a chat
                        log.warning("usage_log_failed %s", type(exc).__name__)
            yield ev

    # ------------------------------------------------------------------ same question again in the same chat: reuse the earlier answer (0 tokens)
    _REUSE_MAX = 20   # remembered answers per session (oldest dropped first)

    async def _reuse_key(self, p: Principal, message: str, session_id: str | None) -> str | None:
        """The key under which this message's answer is remembered, or None when it must never be reused: no session, a blocked message,
        or a message whose answer depends on the LAST answer ("simplify it", "example"). "what is it used for" is keyed with the sensor
        "it" means, so it is reused only for the same sensor."""
        if not session_id or not SESSION_ID_RE.match(session_id):
            return None
        v = check_input(message, self.s.max_message_chars)
        if not v.allowed:
            return None
        text = strip_greeting(v.clean)
        q = re.sub(r"\s+", " ", re.sub(r"[^\w\s]", " ", text.lower())).strip()
        q = re.sub(r"\b(?:please|pls|plz)$", "", q).strip()
        if len(q.split()) < 3 and not re.search(r"\w{4,}", q):
            return None
        if self.appkb:
            ents = self.appkb.detect(text)
            if self.appkb.is_rewrite_request(text, ents) or self.appkb.is_example_request(text):
                return None
            if self.s.enable_converse and refers_to_answer(text, await self.sessions.get(p.user_id, session_id), bool(ents.sensors or ents.blocks or ents.applications or ents.kits)):
                return None   # "done next" / "why" mean something different every time: never a pasted old answer (2 Dec live: step 2 again)
            if _FOLLOW_SENSOR_Q.search(text) and not ents.strong:   # "it" / "the sensor" / "VCC": which sensor decides the answer
                state = await self.sessions.get(p.user_id, session_id)
                last = self._last_sensor(state)
                return f"{q}|{last}" if last else None
        elif _FOLLOW_SENSOR_Q.search(text) or len(q.split()) <= 2:
            return None
        return q

    async def _serve_reuse(self, p: Principal, sid: str, state: SessionState, message: str, rec: dict) -> AsyncIterator[Event]:
        """The answer given earlier in this session, pasted again: no model call."""
        base = {"session_id": sid, "intent": rec.get("intent", "general_tech"), "router_tokens": 0, "shortcut": True, "naive_tokens": 0}
        yield {"type": "meta", **base}
        answer = rec["answer"]
        for chunk in _chunks(answer):
            yield {"type": "token", "t": chunk}
        await self._persist_turn(p, sid, state, message, answer)
        yield self._done(base, answer, grounded=bool(rec.get("grounded")), sources=list(rec.get("sources") or []), cache_hit="session",
                         standalone_query=message, input_tokens=0, output_tokens=0, tokens_total=0,
                         naive_tokens=self._naive(p, state, message))

    async def _remember_answer(self, p: Principal, sid: str, key: str, ev: dict) -> None:
        """Keep a model-written answer for a repeat of the question. Not kept: answers that cost nothing anyway (templates), blocked or replaced
        answers, and answers cut off by the token limit."""
        if not ev.get("tokens_total") or ev.get("refused_reason") or ev.get("truncated") or ev.get("cache_hit") or not ev.get("answer"):
            return
        if ev.get("intent") not in (Intent.general_tech.value, Intent.platform_faq.value):
            return   # only plain knowledge or general answers are kept
        try:
            state = await self.sessions.get(p.user_id, sid)
            state.answers.pop(key, None)
            state.answers[key] = {"answer": ev["answer"], "sources": list(ev.get("sources") or [])[:3], "intent": ev.get("intent", ""), "grounded": bool(ev.get("grounded"))}
            while len(state.answers) > self._REUSE_MAX:
                state.answers.pop(next(iter(state.answers)))
            await self.sessions.save(p.user_id, sid, state)
        except Exception as exc:  # noqa: BLE001 - remembering must never break a chat
            log.warning("remember_answer_failed %s", type(exc).__name__)

    def _safety(self, message: str, ev: dict) -> list[dict]:
        """Student safety warnings for this answer: from the question, the sensors it is about (message + answer sources) and the answer text."""
        try:
            # the sensors the student NAMED; the sources of the answer count only for a follow-up ("how do I connect it?")
            follow_up = bool(_SINGULAR_REF.search(message) or re.search(r"\b(?:this|these|that|them|those|here)\b", message, re.I))
            sensors = self.appkb.detect(message + (" " + " ".join(ev.get("sources") or []) if follow_up else "")).sensors if self.appkb else []
            kind = ev.get("canned") or ("grounded" if ev.get("grounded") else None)
            return safety_warnings(message, ev.get("answer", ""), sensors, kind, ev.get("intent"))
        except Exception as exc:  # noqa: BLE001 - a warning must never break a chat
            log.warning("safety_failed %s", type(exc).__name__)
            return []

    async def _run(self, p: Principal, message: str, session_id: str | None) -> AsyncIterator[Event]:
        sid = session_id or uuid.uuid4().hex
        base: dict[str, Any] = {"session_id": sid, "intent": "blocked", "router_tokens": 0}

        # L1: deterministic input guardrails. Blocked messages cost 0 LLM tokens and touch no session.
        verdict = check_input(message, self.s.max_message_chars)
        if not verdict.allowed:
            yield {"type": "meta", **base}
            yield self._done(base, verdict.reply or UNSAFE_REPLY, grounded=False, refused_reason=verdict.reason)
            return
        message = verdict.clean  # PII-redacted: the only form that reaches an LLM, cache or logs

        if self.budget and await self.budget.exceeded(p):
            yield {"type": "meta", **base, "intent": "budget"}
            yield self._done(base, BUDGET_REPLY, grounded=False, refused_reason="budget_exceeded")
            return

        message = normalize_typos(strip_greeting(message))   # "hello tell me about grovator" is the question "tell me about grovator"; "wehre can i use it" is "where can i use it"
        parts, dropped = split_questions(message)
        if len(parts) > 1:   # several questions in one message: each is answered on its own, never just the first or the wrong one
            async for ev in self._multi(p, parts, dropped, sid):
                yield ev
            return
        message = parts[0]

        state = await self.sessions.get(p.user_id, sid)
        res = resolve(message, state)   # "yes all those" / "i didnt ask this": the question they stand for (chat/resolve.py)
        message = res.message
        if res.kind == "repeat":   # "can you repeat please": the same answer, word for word, 0 tokens
            async for ev in self._serve_app(p, sid, state, "can you repeat that", AppAnswer("repeat", message, [], grounded=True), base):
                yield ev
            return
        if message == MORE_ABOUT_ALL and state.turns:   # "yes all those" after an answer with nothing open: that answer, item by item
            prev = state.turns[-1].assistant
            async for ev in self._general(p, sid, state, message, message, {**base}, extra_note="PREVIOUS ANSWER:\n" + truncate_tokens(prev, 700) + "\n\n",
                                          system=REWRITE_SYSTEM, no_wiring=not mentions_wiring(prev), prev_in_note=True):
                yield ev
            return
        if self.s.enable_resolve_llm and self.appkb and not _COMPLAINT.match(message) and not _INSIST.match(message):
            named = self.appkb.detect(message)
            if not (self.s.enable_converse and refers_to_answer(message, state, False)) and not self.appkb.is_example_request(message) and needs_model(message, state, bool(named.sensors or named.blocks or named.applications or named.kits or self.appkb.bare_word_sensor(message))):
                message, spent = await self._resolve_with_model(p, state, message)
                base["router_tokens"] += spent
        r = Request(p, sid, state, message, base)
        if not res.kind and (reply := self._small_talk(r)) is not None:
            async for ev in reply:
                yield ev
            return
        if _COMPLAINT.match(message):   # "you are not answering properly": an apology only, 0 tokens
            base = {**base, "intent": Intent.smalltalk.value, "naive_tokens": 0}
            yield {"type": "meta", **base}
            await self._persist_turn(p, sid, state, message, SORRY_REPLY, keep_question=True)
            yield self._done(base, SORRY_REPLY, grounded=False, tokens_total=0)
            return
        if state.turns and _INSIST.match(message):   # "no i want you to tell me", "pleaseeee": the previous question again, answered directly
            message = state.turns[-1].user.removesuffix(INSIST_TAIL) + INSIST_TAIL
        had_history = bool(state.turns or state.summary)
        r.message, r.had_history = message, had_history
        r.mentioned = mentioned = self.hw.detect(message) if self.hw.devices else []
        if self.appkb:
            ents, app_recent = self.appkb.detect(message), self._recent_entities(state)
            bare = None if ents.sensors else self.appkb.bare_word_sensor(message)
            if bare:   # "alcohol": that sensor, never a rewrite of the chat
                ents = Entities(sensors=[bare], kits=list(ents.kits))
            if mentioned and not ents.strong and self.appkb.claims(message, ents, app_recent):
                mentioned = []  # "LED 2", "LED 3 OFF": the lesson's LEDs, not the gateway's generic LED module
            r.ents, r.recent, r.mentioned = ents, app_recent, mentioned
            if (reply := self._app_routes(r)) is not None:
                async for ev in reply:
                    yield ev
                return
        if (reply := self._ask_which(r)) is not None:
            async for ev in reply:
                yield ev
            return
        if r.mentioned:
            state.focus = r.mentioned[:3]  # the sensor(s) now being discussed; saved with the turn
        async for ev in self._from_template(r) or self._answer_from_docs(r):
            yield ev

    # ------------------------------------------------------------------ application assistant
    def _last_sensor(self, state: SessionState) -> str | None:
        """The catalog sensor this chat is about: the one stored with the session (30 Nov: "it" drifted to sensors named in the bot's own
        answers), else the student's own recent words, then the assistant's."""
        if state.sensor and state.sensor in self.appkb.k.sensors:
            return state.sensor
        if state.sensor == "-":
            return None
        for t in reversed(state.turns[-3:]):
            found = self.appkb.detect(t.user).sensors or ([b] if (b := self.appkb.bare_word_sensor(t.user)) else [])
            if found:
                return found[0]
        for t in reversed(state.turns[-1:]):
            found = self.appkb.detect(t.assistant).sensors
            if 1 <= len(found) <= 2:   # an answer about one or two sensors; a LIST (the 59-sensor catalog) is not "the sensor we were on"
                return found[0]
        return None

    def _names_part(self, message: str) -> bool:
        """Did the student name a sensor / block / application? (Then an honest "I don't have that detail" is useful; otherwise it is noise.)"""
        if not self.appkb:
            return True
        e = self.appkb.detect(message)
        return bool(e.sensors or e.blocks or e.applications or self.appkb.bare_word_sensor(message))

    def _sensor_ids(self, text: str) -> list[str]:
        """The kit sensors a text names. A list line led by a short title ("**Motion**: detects people") counts as naming that sensor."""
        k = self.appkb.k.sensors
        ids = [x for x in self.appkb.detect(text).sensors if x in k and k[x].kit_connections]
        if not ids:
            lead = re.match(r"^\s*(?:[-*\u2022]|\d{1,2}[.)])?\s*\**([^:*\n\u2013]{2,40}?)\**\s*[:\u2013-]", text)
            if lead:
                found = self.appkb.detect(lead.group(1) + " sensor").sensors or ([b] if (b := self.appkb.bare_word_sensor(lead.group(1))) else [])
                ids = [x for x in found if x in k and k[x].kit_connections]
        return ids

    def _focus_facts(self, state: SessionState, wiring: bool = False) -> str | None:
        """The kit facts of the sensor the chat is on, so a follow-up about a step stays grounded (pins and blocks come from here, never from memory)."""
        sid = self._last_sensor(state) if self.appkb else None
        if not sid or sid not in self.appkb.k.sensors or not self.appkb.k.sensors[sid].kit_connections:
            return None
        return self.appkb.sensor_record_text([sid], [], wiring=wiring, limit=1, blocks=True)   # the pin lists only when the student asks about wiring

    def _recent_entities(self, state: SessionState) -> Entities:
        e = Entities()
        for t in state.turns[-2:]:
            e = e.merge(self.appkb.detect(f"{t.user} {t.assistant}"))
        return e

    async def _serve_app(self, p: Principal, sid: str, state: SessionState, message: str, ans: AppAnswer, base: dict,
                         keep_question: bool = False, intent: Intent | None = None) -> AsyncIterator[Event]:
        base = {**base, "intent": (intent or Intent.platform_faq).value, "shortcut": True, "naive_tokens": self._naive(p, state, message)}
        yield {"type": "meta", **base}
        text = teacher_pointer(with_health_note(message, ans.text))
        out = check_output(text, source_text=text, secrets=self._secrets(p))
        for chunk in _chunks(out.text):
            yield {"type": "token", "t": chunk}
        await self._persist_turn(p, sid, state, message, out.text, keep_question=keep_question)
        yield self._done(base, out.text, grounded=ans.grounded and ans.kind != "not_documented", sources=ans.sources, canned=ans.kind,
                         refused_reason="not_documented" if ans.kind == "not_documented" else None, standalone_query=message,
                         connection_table=ans.table, block_stack=ans.blocks, code_blocks=ans.code, images=ans.images, footer=ans.footer,                          input_tokens=0, output_tokens=0, tokens_total=0, naive_tokens=base["naive_tokens"])

    async def _multi(self, p: Principal, parts: list[str], dropped: int, sid: str) -> AsyncIterator[Event]:
        """Several questions in one message: answer each one (at most MAX_PARTS) and return them together, one heading per question."""
        base: dict[str, Any] = {"session_id": sid, "intent": Intent.platform_faq.value, "router_tokens": 0}
        yield {"type": "meta", **base}
        blocks, dones = [], []
        for i, part in enumerate(parts, 1):
            done, failed = None, False
            async for ev in self._run(p, part, sid):
                if ev["type"] == "error":
                    failed = True   # one failed question must not hide the answers to the others
                if ev["type"] == "done":
                    done = ev
            if done is not None:
                dones.append((part, done))
                blocks.append(f"### {i}. {part[:90]}\n\n{done['answer']}")
            elif failed:
                blocks.append(f"### {i}. {part[:90]}\n\nI could not answer this one right now. Please ask it again.")
        if not dones:
            yield {"type": "error", "message": "The assistant is busy right now. Please try again."}
            return
        text = "\n\n".join(blocks) + (f"\n\nI answered the first {len(parts)} questions. Please send the others again." if dropped else "")
        warnings: list[dict] = []
        for part, d in (dones if self.s.show_safety_warnings else []):
            for w in self._safety(part, d):
                if all(w["id"] != x["id"] for x in warnings):
                    warnings.append(w)
        warnings.sort(key=lambda w: 0 if w["level"] == "danger" else 1)
        for chunk in _chunks(text):
            yield {"type": "token", "t": chunk}
        yield self._done(base, text, grounded=all(d.get("grounded") for _, d in dones),
                         sources=list(dict.fromkeys(s for _, d in dones for s in (d.get("sources") or []))),
                         code_blocks=[c for _, d in dones for c in (d.get("code_blocks") or [])], images=[i for _, d in dones for i in (d.get("images") or [])],
                         warnings=warnings[:3], input_tokens=sum(d.get("input_tokens", 0) for _, d in dones), output_tokens=sum(d.get("output_tokens", 0) for _, d in dones),
                         tokens_total=sum(d.get("tokens_total", 0) for _, d in dones), naive_tokens=sum(d.get("naive_tokens", 0) for _, d in dones),
                         standalone_query=" | ".join(parts))

    def _several_sensors(self, message: str, ents: Entities, recent: Entities) -> AppAnswer | None:
        """One wiring template per named sensor (at most 3), joined. Only when EVERY sensor has a template answer: otherwise the model/retrieval path decides."""
        if not self.appkb.record_wants_wiring(message, ents):
            return None
        subs = []
        for sid_ in list(dict.fromkeys(ents.sensors))[:3]:
            a = self.appkb.answer(message, Entities(sensors=[sid_], kits=list(ents.kits)), recent, hw_named=False, page_only=True)
            if a is None or a.kind in ("clarify", "not_documented"):
                return None
            subs.append(a)
        if len(subs) < 2:
            return None
        return AppAnswer(subs[0].kind, "\n\n---\n\n".join(a.text for a in subs), list(dict.fromkeys(x for a in subs for x in a.sources)),
                         grounded=all(a.grounded for a in subs), footer=subs[0].footer)

    async def _persist_turn(self, p: Principal, sid: str, state: SessionState, message: str, answer: str, keep_question: bool = False, on_steps: bool = False) -> None:
        """Save the turn; fold into the rolling summary lazily (only a turn that leaves the 2-turn window)."""
        if keep_question:
            q = state.question
            note_answer(state, message, answer)
            state.question = q
        else:
            note_answer(state, message, answer)
            state.on_steps = on_steps   # a new guide (update_activity) switches it back on
            if self.appkb:
                topicish = bool(_IDEAS.search(message) or _PROBLEM.search(message) or _PARTS_FIRST.search(message) or _IDEAS_FOR.search(message) or self.appkb.purpose_list_q(message))
                update_activity(state, message, answer, self._sensor_ids, topicish)
        state.turns.append(Turn(message, answer))
        state.history_tokens += count_tokens(message) + count_tokens(answer)
        evicted: list[Turn] = []
        if self.s.lazy_summary:
            while len(state.turns) > MAX_TURNS:
                evicted.append(state.turns.pop(0))
            await self.sessions.save(p.user_id, sid, state)
            if self.s.summary_mode == "extractive":
                for t in evicted:  # free: remember WHAT was asked; answers can always be re-retrieved
                    state.summary = fold_summary(state.summary, t.user, self.s.summary_max_tokens)
                await self.sessions.save(p.user_id, sid, state)
            else:
                for t in evicted:
                    self._spawn(self._update_summary(p, sid, t.user, t.assistant))
        else:  # legacy behaviour: summarise every turn
            await self.sessions.save(p.user_id, sid, state)
            self._spawn(self._update_summary(p, sid, message, answer))

    async def _resolve_with_model(self, p: Principal, state: SessionState, message: str) -> tuple[str, int]:
        """One small call: the short follow-up as a standalone question. Any failure or odd result keeps the student's own words."""
        try:
            res = await self.llm.chat(model=self.s.router_model, max_tokens=80, json_mode=True,
                                      messages=[{"role": "system", "content": RESOLVE_SYSTEM}, {"role": "user", "content": build_input(message, state, _gist)}])
        except Exception:
            return message, 0
        spent = res.input_tokens + res.output_tokens
        await self._record(p, spent, "router")
        q = parse_question(res.text, message)
        if q != message and not check_input(q, self.s.max_message_chars).allowed:
            q = message
        return q, spent

    def _naive(self, p: Principal, state: SessionState, message: str) -> int:
        """ESTIMATE of the input a bot WITHOUT retrieval would send for this turn. To answer anything about the
        platform it must carry every document the user can see, plus the whole chat so far, on every message.
        (Not just the open page: a bot that only saw one page could not answer questions about other lessons,
        blocks or tools.) Input only, so comparing it with our total, which includes output tokens, is conservative."""
        site = self.catalog.total_tokens(p) if self.catalog else 0
        return count_tokens(ANSWER_SYSTEM) + site + state.history_tokens + count_tokens(message) + 30

    @staticmethod
    def _secrets(p: Principal) -> list[str]:
        return [p.user_id, p.org_id]

    async def _update_summary(self, p: Principal, sid: str, user_msg: str, answer: str) -> None:
        """Incremental: input is the current summary + ONE turn, never the full history."""
        try:
            old = (await self.sessions.get(p.user_id, sid)).summary
            res = await self.llm.chat(
                model=self.s.router_model,
                messages=[{"role": "system", "content": SUMMARY_SYSTEM},
                          {"role": "user", "content": f"OLD SUMMARY: {old or '(none)'}\nUSER: {truncate_tokens(user_msg, 100)}\n"
                                                      f"ASSISTANT: {truncate_tokens(answer, 150)}"}],
                max_tokens=300,
            )
            await self._record(p, res.input_tokens + res.output_tokens, "summary")
            new = truncate_tokens(res.text.strip(), self.s.summary_max_tokens)
            if not new:
                return
            fresh = await self.sessions.get(p.user_id, sid)  # re-read: a newer turn may have been saved
            fresh.summary = new
            await self.sessions.save(p.user_id, sid, fresh)
        except Exception as exc:  # noqa: BLE001 - background; never break the chat
            log.warning("summary_update_failed %s", type(exc).__name__)
