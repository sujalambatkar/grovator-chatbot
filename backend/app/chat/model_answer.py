"""Model-written answers: the call itself, prompt fitting, and the guards on what comes back."""
import logging
import math
import re
from collections.abc import AsyncIterator
from dataclasses import replace as dc_replace

from app.chat.budget import OUTPUT_CAP, TurnBudget
from app.chat.appkb import with_health_note
from app.guardrails.format import list_promise, drop_needless_disclaimer, drop_self_correction, fix_count_intro, structure, teacher_pointer, unnumber_single, is_yes_no, renumber, strip_meta, arithmetic_errors, drop_empty_tail, drop_stray_verdict, plain_math, strip_wiring, trim_cut_off
from app.chat.flow import LOOP_REPLY, deflects_from_guide, is_repeat_of, step_reply
from app.guardrails.safety import strip_unsafe_instructions
from app.chat.router import Intent
from app.core.auth import Principal
from app.guardrails.output import OutputVerdict, check_output, unsupported_parts, unsupported_pins, unsupported_voltages
from app.llm.llm_client import LLMError
from app.llm.prompts import (
    COMPARE_SYSTEM, PARTS_SYSTEM, IDEAS_SYSTEM, GENERAL_SYSTEM, YES_NO_HINT, UNVERIFIED_PIN_REPLY,
)
from app.memory.session import MAX_TURNS, SessionState
from app.rag.tokens import count_tokens, truncate_tokens

from app.chat.patterns import (
    _chunks, _drop_sentences, _gist, _CITATION, is_deflection, _REFUSAL,
)
from app.chat.request import Event

log = logging.getLogger("grovator.chat")  # NEVER log raw user text


def add_usage(first, second):
    """The final record of a retry, carrying the tokens of both calls."""
    if first and second:
        return dc_replace(second, input_tokens=first.input_tokens + second.input_tokens,
                          output_tokens=first.output_tokens + second.output_tokens)
    return second or first


def with_note(msgs: list[dict[str, str]], note: str) -> list[dict[str, str]]:
    """The same prompt with a correction added to the last message (for a retry)."""
    return [*msgs[:-1], {"role": "user", "content": msgs[-1]["content"] + note}]


class ModelAnswerMixin:
    async def _call_model(self, p: Principal, msgs: list[dict[str, str]], budget: TurnBudget):
        """One answer call, capped by the turn budget and recorded. Returns (text, final)."""
        parts, fin = [], None
        # Consume the model stream server-side. NOTHING is sent to the client until the output guard has
        # approved the full text, so a leak can never reach the wire (see DECISIONS D31).
        token = OUTPUT_CAP.set(budget.cap(msgs))
        try:
            async for kind, val in self.llm.answer_stream(msgs):
                if kind == "delta":
                    parts.append(val)
                else:
                    fin = val
        finally:
            OUTPUT_CAP.reset(token)
        budget.charge(fin)
        if fin:
            await self._record(p, fin.input_tokens, "answer_in")
            await self._record(p, fin.output_tokens, "answer_out")
        return (fin.text if fin else "".join(parts)).strip(), fin

    async def _general(self, p: Principal, sid: str, state: SessionState, message: str, query: str, base: dict, extra_note: str = "", system: str = GENERAL_SYSTEM, no_wiring: bool = False,
                       knowledge: str | None = None, sources: list[str] | None = None, prev_in_note: bool = False, no_pins: bool = False,
                       history: bool = True, real_steps: bool = False, converse: bool = False, intro: str = "", stepping: bool = False) -> AsyncIterator[Event]:
        """General technology/science question: model knowledge, no retrieval, no 'from the docs' claim.
        With `knowledge` (a sensor record) the answer is grounded in that record: pins and voltages must come from it."""
        base = {**base, "intent": Intent.general_tech.value}
        yield {"type": "meta", **base}
        app = next(iter(self.appkb.apps.values()), None) if self.appkb else None
        roomy = converse or real_steps or system in (IDEAS_SYSTEM, PARTS_SYSTEM, COMPARE_SYSTEM)   # answers that must be complete: a cut list / guide broke the chat (3 Dec)
        budget = TurnBudget(self.s.model_copy(update={"turn_token_budget": self.s.followup_turn_token_budget, "answer_max_tokens": self.s.followup_answer_max_tokens}) if roomy else self.s,
                            spent=base.get("router_tokens", 0))
        project = f"PROJECT NOTES: the student is working on '{app.title}': {app.summary}\n\n" if app else ""
        system_msg = {"role": "system", "content": system + (YES_NO_HINT if is_yes_no(message) else "")}
        msgs, note = self._fit_general(budget, system_msg, state, extra_note, project, query, prev_in_note, history, full=converse)

        async def once(m):
            text, fin = await self._call_model(p, m, budget)
            return fin, _CITATION.sub("", text)

        try:
            fin, raw = await once(msgs)
            retry = with_note(msgs, "\n\nThis is a harmless school science question. Answer it simply, in 2 to 4 sentences.")
            if _REFUSAL.match(raw) and len(raw) < 160 and budget.can_retry(retry):   # the model sometimes refuses a harmless science question ("what is alcohol?"): ask once more
                fin2, raw2 = await once(retry)
                if raw2 and not _REFUSAL.match(raw2):
                    fin, raw = add_usage(fin, fin2), raw2
            want, got = list_promise(raw)   # "Here are 3 ideas:" over ONE idea (3 Dec): one retry that names what is missing
            if got < want:
                more = with_note(msgs, f"\n\nYou promised {want} items but wrote only {got}. Write all {want}, each in one or two short sentences.")
                if budget.can_retry(more):
                    log.info("list_promise_retry want=%d got=%d", want, got)
                    fin2, raw2 = await once(more)
                    if raw2 and list_promise(raw2)[1] >= got:
                        fin, raw = add_usage(fin, fin2), raw2
            direct = with_note(msgs, "\n\nAnswer the question itself now from general knowledge, "
                                                                                     "in 2 to 4 short lines. Do not tell the student to look elsewhere.")
            if is_deflection(message, raw) and budget.can_retry(direct):   # 1 Dec: "give examples of ultrasonic applications" got "check your kit documentation"
                log.info("deflection_retry")
                fin2, raw2 = await once(direct)
                if raw2 and not is_deflection(message, raw2):
                    fin, raw = add_usage(fin, fin2), raw2
            raw = self._tidy(drop_stray_verdict(message, raw), fin, named=self._names_part(message))
            if no_wiring or no_pins:
                raw = strip_wiring(raw, pins_only=not no_wiring)

            async def gen(m):
                f, r = await once(m)
                return r, f
            raw, fin = await self._block_guard(raw, fin, msgs, gen, message, budget)
            if real_steps and self.appkb:   # a build guide: every numbered bold step must be a real block (1 Dec: "**set up**", "**repeat**")
                raw = self.appkb.keep_real_block_steps(raw, f"{message}\n{knowledge or ''}")
            raw, fin = await self._fact_guard(raw, fin, msgs, gen, message, f"{knowledge if knowledge is not None else self.app_text}\n{note}", budget)
        except LLMError as exc:
            log.error("general_failed cause=%r", exc.__cause__)
            yield {"type": "error", "message": "The assistant is busy right now. Please try again."}
            return
        # leak/vendor checks stay on; there is no grounding check (the answer is general knowledge) and no number check
        def verdict(text: str):
            o = check_output(text, source_text=f"{note}{message}", secrets=self._secrets(p), min_support=0.0, numbers_source=raw)
            bad = []
            if o.action != "replaced":
                bad = unsupported_pins(o.text, knowledge if knowledge is not None else self.app_text, message)
                if knowledge is not None:
                    bad += unsupported_voltages(o.text, knowledge, message)
            return o, bad

        out, bad = verdict(raw)
        if bad:   # an answer with a pin or voltage the documentation lacks gets one strict retry before the fixed safe reply (28 Nov: a pump question lost its whole answer to one invented pin)
            log.warning("unsupported_pin_or_voltage_retry n=%d", len(bad))
            strict = with_note(msgs, "\n\nName no GPIO number and no voltage that is not written in the CONTEXT. Give no examples. If it is not documented, say so.")
            if budget.can_retry(strict):
                try:
                    fin3, raw3 = await once(strict)
                    fin = add_usage(fin, fin3)
                    raw = drop_stray_verdict(message, raw3)
                    out, bad = verdict(raw)
                except LLMError:
                    pass
            if bad:   # no room for a retry, or it invented again: drop only the sentences that name the pin / voltage
                kept = _drop_sentences(out.text if out.action != "replaced" else raw, bad)
                if kept:
                    out, bad = verdict(kept)
        if bad:
            out = OutputVerdict(UNVERIFIED_PIN_REPLY, "replaced", "unsupported_pin")  # never name a pin or voltage the record does not contain
        blocked = out.action == "replaced"
        text = out.text if blocked else with_health_note(message, renumber(out.text))
        if converse and stepping and not blocked and state.guide and state.step:   # the answer must explain THE step the code says (3 Dec live: "Step 2" for step 1)
            want = min(state.step, len(state.guide))
            m = re.match(r"\W*Step (\d+) of \d+", text)
            if m and int(m.group(1)) != want:
                again = with_note(msgs, f"\n\nExplain step {want} of {len(state.guide)} only ({state.guide[want - 1]}). Start with **Step {want} of {len(state.guide)}**.")
                if budget.can_retry(again):
                    try:
                        fin4, raw4 = await once(again)
                        fin = add_usage(fin, fin4)
                        text = structure(self._tidy(drop_stray_verdict(message, raw4), fin4))
                    except LLMError:
                        pass
                m = re.match(r"\W*Step (\d+) of \d+", text)
                if m and int(m.group(1)) != want:
                    text = step_reply(state)
        if converse and not blocked:
            if stepping and state.guide and deflects_from_guide(text) and step_reply(state):
                text = step_reply(state)   # "I don't have the next steps" with the guide in the chat: the step itself, from the guide
            elif state.turns and len(message.split()) <= 6 and is_repeat_of(text, state.turns[-1].assistant):
                text = LOOP_REPLY
        if intro and not blocked and not re.match(r"\W*(?:great|nice|sure|here|you can)\b", text, re.I):   # a friendly lead-in, from code so it is never forgotten (3 Dec)
            text = f"{intro}\n\n{text}"
        for chunk in _chunks(text):
            yield {"type": "token", "t": chunk}
        if not blocked:
            await self._persist_turn(p, sid, state, message, text, on_steps=stepping)
        gave_up = text.startswith("I don't have that") and len(re.findall(r"[A-Za-z]+", text)) < 25   # only the "I don't have that information yet" reply: not an answer
        progress = {"step": min(state.step, len(state.guide)), "of": len(state.guide)} if converse and stepping and state.guide and state.step and not blocked else None   # "Step 2 of 7" in the widget
        yield self._done(base, text, grounded=knowledge is not None and not blocked and not gave_up, refused_reason=out.reason if blocked else None, sources=sources or [], progress=progress,
                         input_tokens=fin.input_tokens if fin else 0, output_tokens=fin.output_tokens if fin else 0,
                         model=fin.model if fin else None, standalone_query=query, truncated=bool(fin and fin.finish_reason == "length"),
                         naive_tokens=self._naive(p, state, message),
                         tokens_total=base["router_tokens"] + (fin.input_tokens + fin.output_tokens if fin else 0))

    def _fit_general(self, budget: TurnBudget, system_msg: dict, state: SessionState, extra_note: str, project: str, query: str,
                     prev_in_note: bool, history: bool = True, full: bool = False) -> tuple[list[dict[str, str]], str]:
        """The general / sensor-record prompt, cut to the turn budget. Order of cuts (least useful first): older turns (their questions stay,
        listed under EARLIER), kit pin lists, extra FAQ entries, the last answer, the summary, then the end of the notes.
        Never cut: the system rules, the question, the first lines of the notes (what the sensor is, its blocks)."""
        hist = self._compact_history(state, last_answer=not prev_in_note, full=full) if history else []   # a build guide is self-contained (1 Dec: it re-answered old questions)
        moved: list[str] = []
        note_x, last_cap, sum_cap = extra_note, (self.s.followup_message_tokens if full else self.s.general_history_tokens), self.s.summary_max_tokens   # a chat keeps its last answer long: a cut copy made the model "correct" it (3 Dec)
        q = f"QUESTION: {truncate_tokens(query, 300)}"

        def build() -> tuple[list[dict[str, str]], str]:
            older = truncate_tokens("; ".join(x for x in [state.summary if history else "", *moved] if x), sum_cap)
            earlier = f"EARLIER IN THIS CHAT (older questions): {older}\n\n" if older else ""
            note = earlier + (note_x.rstrip() + "\n\n" if note_x.strip() else "") + project
            h = [dict(m) for m in hist]
            if h and h[-1]["role"] == "assistant" and not prev_in_note:
                cut = truncate_tokens(h[-1]["content"], last_cap)
                if cut != h[-1]["content"] and "student saw the complete answer" not in cut:
                    cut += "\n(Shortened here. The student saw the complete answer.)"
                h[-1]["content"] = cut
            return [system_msg, *h, {"role": "user", "content": note + q}], note

        steps = ["older"] * max(0, len(hist) // 2 - 1) + ["pins", "faq", "last100", "summary40", "last40", "nohist", "summary30", "notes"]
        msgs, note = build()
        for step in steps:
            if budget.fits(msgs):
                break
            if step == "older" and len(hist) > 2:
                moved.append(hist[0]["content"])
                hist = hist[2:]
            elif step == "pins":
                note_x = "\n".join(ln for ln in note_x.split("\n") if not ln.startswith("Pins of the "))
            elif step == "faq" and "\n- Q: " in note_x:
                head, _, rest = note_x.partition("\n- Q: ")
                note_x = head + "\n- Q: " + rest.split("\n- Q: ")[0] + "\n\n"
            elif step == "last100":
                last_cap = min(last_cap, 100)
            elif step == "summary40":
                sum_cap = min(sum_cap, 40)
            elif step == "summary30":
                sum_cap = min(sum_cap, 30)
            elif step == "last40":
                last_cap = min(last_cap, 40)
            elif step == "nohist" and hist:   # the last turn's question stays, listed under EARLIER
                moved.append(hist[0]["content"])
                hist = []
            elif step == "notes":
                fixed = budget.est(build()[0]) - math.ceil(count_tokens(note_x) * budget.f)
                room = int((budget.total - budget.spent - budget.reserve - fixed) / budget.f)
                recs = re.split(r"(?=SENSOR RECORD: )", note_x)
                if len(recs) > 2:   # several sensor records: each keeps an equal share from its start (what it is, its blocks), not just the first
                    head, body = recs[0], [self._core_first(r) for r in recs[1:]]
                    cores = [count_tokens("\n".join(r.split("\n")[:3])) for r in body]   # header, what it is, block names
                    left = room - count_tokens(head) - 2 * len(body)
                    if sum(cores) <= left:   # every core fits whole; the rest of the room is shared out for wiring
                        caps = [c + (left - sum(cores)) // len(body) for c in cores]
                    else:
                        caps = [max(40, left // len(body))] * len(body)
                    note_x = head + "\n\n".join(truncate_tokens(r, c) for r, c in zip(body, caps))
                else:
                    note_x = truncate_tokens(note_x, max(60, room))
            msgs, note = build()
        return msgs, note

    def _core_first(self, record: str) -> str:
        """A sensor record about to be shortened: header and the whole "What it is" (how it behaves), block NAMES without their
        descriptions, then the wiring (cut first)."""
        lines = record.strip().split("\n")
        titles = sorted((b.title for b in self.appkb.k.blocks.values()), key=len, reverse=True) if self.appkb else []
        for i, ln in enumerate(lines):
            if ln.startswith("Blocks (") and titles:
                names = [next((t for t in titles if c.strip().startswith(t)), c.split(": ")[0].strip()) for c in ln.split(": ", 1)[1].split("; ")]
                names = [n for n in dict.fromkeys(names) if "(named)" not in n]   # "Set Buzzer (named) ..." repeats "Set Buzzer ..."
                lines[i] = "Blocks: " + "; ".join(names)
        return "\n".join(lines)

    def _compact_history(self, state: SessionState, last_answer: bool = True, full: bool = False) -> list[dict[str, str]]:
        """The chat so far, in few tokens: every recent question, the gist (first sentence) of each earlier answer, and the LAST answer in
        full (~general_history_tokens), because follow-ups mostly refer to it. last_answer=False: the caller already put that answer in its note."""
        turns = state.turns[-MAX_TURNS:]
        out: list[dict[str, str]] = []
        for i, t in enumerate(turns):
            last = i == len(turns) - 1
            if full:   # a conversation: every recent turn as it was said (2 Dec), each answer cut only when it is huge
                ans = truncate_tokens(t.assistant, self.s.followup_message_tokens)
                if ans != t.assistant:   # never let the model think its own long answer was incomplete (3 Dec: it "corrected" a list it only saw shortened)
                    ans += "\n(Shortened here. The student saw the complete answer.)"
            elif last and last_answer:
                ans = truncate_tokens(t.assistant, self.s.general_history_tokens)
            elif last:
                ans = "(my previous answer is given below)"
            else:
                ans = _gist(t.assistant)
            out += [{"role": "user", "content": truncate_tokens(t.user, 80)}, {"role": "assistant", "content": ans}]
        if out and state.topic and state.topic not in out[0]["content"]:
            out[0] = {**out[0], "content": f"(What this chat is about: {truncate_tokens(state.topic, 40)}) " + out[0]["content"]}
        return out

    @staticmethod
    def _tidy(raw: str, fin, named: bool = True) -> str:
        """A model answer as students read it: no unfinished tail when the token limit cut it, no LaTeX."""
        if fin is not None and getattr(fin, "finish_reason", None) == "length":
            raw = trim_cut_off(raw)
        return structure(fix_count_intro(unnumber_single(drop_empty_tail(drop_needless_disclaimer(drop_self_correction(teacher_pointer(strip_meta(strip_unsafe_instructions(plain_math(raw))))), named))))) or raw

    async def _block_guard(self, raw: str, fin, msgs: list[dict[str, str]], gen, message: str, budget: TurnBudget | None = None):
        """Never show a block that is not in the block sheet: one strict retry with the real names (if the budget has room), then drop the
        lines that still name one."""
        if not self.appkb or not self.appkb.unknown_block_names(raw):
            return raw, fin
        raw = self.appkb.fix_near_block_names(raw, message)   # "Turn On Buzzer" -> "Turn On/Off Buzzer": the real name, not a dropped line
        bad = self.appkb.unknown_block_names(raw)
        if not bad:
            return raw, fin
        log.warning("unknown_block_retry n=%d", len(bad))
        real = self.appkb.block_titles_for(f"{message} {raw}")
        note = ("\n\nThese block names do not exist: " + ", ".join(bad) + ". Use only block names from this list"
                + (": " + "; ".join(real) if real else " (none is documented for this)") + ". If no block fits a step, say that block is not documented.")
        retry = with_note(msgs, note)
        if budget is not None and not budget.can_retry(retry):
            raw2, fin2 = raw, None
        else:
            raw2, fin2 = await gen(retry)
        if fin2 is not None:
            fin2 = add_usage(fin, fin2)
            raw2 = self._tidy(drop_stray_verdict(message, _CITATION.sub("", raw2.strip())), fin2)
        still = self.appkb.unknown_block_names(raw2)
        if still:
            kept = [ln for ln in raw2.split("\n") if not any(b in ln for b in still)]
            raw2 = "\n".join(kept).strip() or ("I couldn't confirm the block names for this, so I won't guess. "
                                                "Ask me which blocks a specific sensor needs, or check the block palette in your editor.")
        return raw2, fin2 if fin2 is not None else fin

    async def _fact_guard(self, raw: str, fin, msgs: list[dict[str, str]], gen, message: str, known: str, budget: TurnBudget | None = None):
        """A wrong calculation or a part nobody documented ("DS18B20", "MOSFET"): one strict retry, then the offending lines are dropped."""
        wrong, parts = arithmetic_errors(raw), unsupported_parts(raw, known, message)
        if not wrong and not parts:
            return raw, fin
        log.warning("fact_guard_retry math=%d parts=%d", len(wrong), len(parts))
        note = ""
        if wrong:
            note += "\n\nCheck every calculation step by step: " + "; ".join(wrong) + ". Divide or multiply only once for each step."
        if parts:
            note += "\n\nDo not mention " + ", ".join(parts) + ": it is not in the documentation."
        retry = with_note(msgs, note)
        if budget is not None and not budget.can_retry(retry):
            raw2, fin2 = raw, None
        else:
            raw2, fin2 = await gen(retry)
        if fin2 is not None:
            fin2 = add_usage(fin, fin2)
            raw2 = self._tidy(drop_stray_verdict(message, _CITATION.sub("", raw2.strip())), fin2)
        still_parts = unsupported_parts(raw2, known, message)
        if arithmetic_errors(raw2) or still_parts:
            part_re = re.compile(r"\b(?:" + "|".join(still_parts) + r")s?\b", re.I) if still_parts else None
            kept = []
            for ln in raw2.split("\n"):
                if arithmetic_errors(ln):
                    continue
                if part_re and part_re.search(ln):
                    ln = " ".join(x for x in re.split(r"(?<=[.!?])\s+", ln) if not part_re.search(x))
                kept.append(ln)
            raw2 = drop_empty_tail(re.sub(r"\n{3,}", "\n\n", "\n".join(kept))).strip() or "I couldn't verify that, so I won't guess. Ask me about a specific sensor, block or connection."
        return raw2, fin2 if fin2 is not None else fin
