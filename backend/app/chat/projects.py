"""Projects: choosing parts and writing build guides."""
import json
import re
from collections.abc import AsyncIterator

from app.chat.appkb import AppAnswer, Entities
from app.core.auth import Principal
from app.llm.prompts import (
    OUTLINE_SYSTEM, PARTS_SYSTEM, SELECT_SYSTEM,
    BUILD_SYSTEM,
)
from app.memory.session import SessionState

from app.chat.patterns import (
    _ALARM, _PURPOSE_STOP, _PLURAL_REF, BUILD_ASK,
)
from app.chat.request import Event


class ProjectsMixin:
    def _first_project(self, ids: list[str]) -> list[str]:
        """The simplest project from a list of parts: the first input and the first output."""
        k = self.appkb.k.sensors
        outs = [x for x in ids if x in k and "output" in (k[x].category or "").lower()]
        ins = [x for x in ids if x in k and x not in outs]
        simple = sorted(outs, key=lambda x: next((i for i, w in enumerate(("buzzer", "led", "lcd")) if w in k[x].name.lower()), 9))   # the easiest output to see / hear first
        return (ins[:1] + simple[:1]) or ids[:2]

    @staticmethod
    def _has_purpose(message: str) -> bool:
        """Does the message say WHAT is being built ("parking helper"), or only "this project"?"""
        m = re.search(r"\b(?:build|make|create|design|do)\b\s+(?:a |an |the |my |our )?(.{3,60})$", message.lower())
        words = re.findall(r"[a-z]{3,}", m.group(1) if m else message.lower())
        return any(w not in _PURPOSE_STOP and not re.match(r"^(?:p*rojects?|applicat\w*|ideas?|exampl\w*|steps?|tutorial|guide)$", w) for w in words)

    async def _select_parts(self, p: Principal, state: SessionState, message: str) -> tuple[list[str], int]:
        """The model chooses the kit parts for ANY project from the whole parts list (ids); anything wrong or any failure -> ([], 0) and the keyword list decides.
        The connections and block names of the chosen parts still come from the kit data, never from the model."""
        kb = self.appkb
        user = (f"CHAT TOPIC: {state.topic or '-'}\nEARLIER REQUEST: {state.question or '-'}\nPROJECT: {' '.join(message.split())[:300]}\nPARTS:\n{kb.part_menu()}")
        try:
            res = await self.llm.chat(model=self.s.router_model, max_tokens=120, json_mode=True,
                                      messages=[{"role": "system", "content": SELECT_SYSTEM}, {"role": "user", "content": user}])
        except Exception:
            return [], 0
        spent = res.input_tokens + res.output_tokens
        await self._record(p, spent, "router")
        try:
            raw = json.loads(res.text).get("ids", [])
        except Exception:
            return [], spent
        ids = [x for x in dict.fromkeys(str(i).strip() for i in raw if isinstance(i, (str, int))) if x in kb.k.sensors and kb.k.sensors[x].kit_connections]
        return ids[:4], spent

    async def _build_guide(self, p: Principal, sid: str, state: SessionState, message: str, ents: Entities, base: dict, all_at_once: bool = False) -> AsyncIterator[Event]:
        """The sensors of the project: named now, else the one being discussed (or the parts of the ideas just given), else the ones whose
        description fits what the project is for. Then a short guide: parts, connections, blocks (names checked by the block guard)."""
        kb = self.appkb
        if state.turns and _PLURAL_REF.search(message) and not ents.sensors and not all_at_once:   # "how do I create THESE projects": each idea's parts and blocks
            each = kb.ideas_parts(state.turns[-1].assistant)
            if each:
                async for ev in self._serve_app(p, sid, state, message, each, base):
                    yield ev
                return
        ids = [x for x in ents.sensors if x in kb.k.sensors and kb.k.sensors[x].kit_connections]
        if not ids and state.turns:   # "let's build the second one" / "build the automatic classroom lights": that idea's parts
            ids = kb.idea_choice(state.turns[-1].assistant, message)
        if not ids and self.s.enable_select_llm and not ents.sensors and self._has_purpose(message):   # the MODEL chooses the parts for any project (3 Dec: "self driving car" got the parking parts)
            ids, spent = await self._select_parts(p, state, message)
            base = {**base, "router_tokens": base.get("router_tokens", 0) + spent}
        if not ids:   # what the message says it is FOR ("parking helper" -> the ultrasonic sensor); before any remembered sensor (3 Dec: a stale Servo won)
            ids = kb.sensors_for_project(message)
        if not ids and not self._has_purpose(message) and state.sensor and state.sensor != "-" and state.sensor in kb.k.sensors:
            ids = [state.sensor]   # only "this project" / "it": the sensor the chat is on
        if not ids and state.turns and kb.ideas_parts(state.turns[-1].assistant):   # only an IDEAS list names the parts of "the project", never a catalog list
            ids = [x for x in kb.detect(state.turns[-1].assistant).sensors if kb.k.sensors.get(x) and kb.k.sensors[x].kit_connections][:3]
        if not ids and self._has_purpose(message) and all_at_once:   # everything at once for a project the files do not map: parts AND the whole outline
            parts = kb.part_names()
            state.topic = " ".join(message.split())[:200]
            async for ev in self._general(p, sid, state, message, message, base, extra_note="KIT PARTS: " + parts + "\n\n", system=OUTLINE_SYSTEM, knowledge=parts,
                                          sources=["Grovator kit parts list"], no_pins=True):
                yield ev
            return
        if not ids and self._has_purpose(message):   # a project the files do not map ("plant watering buddy"): the model picks the parts from the kit's list, then offers the guide
            parts = kb.part_names()
            state.topic = " ".join(message.split())[:200]
            async for ev in self._general(p, sid, state, message, message, base, extra_note="KIT PARTS: " + parts + "\n\n", system=PARTS_SYSTEM, knowledge=parts,
                                          sources=["Grovator kit parts list"], no_pins=True):
                yield ev
            return
        if not ids:
            async for ev in self._serve_app(p, sid, state, message, AppAnswer("clarify", BUILD_ASK, [], grounded=False), base):
                yield ev
            return
        if _ALARM.search(f"{message} {state.topic}") and not any("buzzer" in kb.k.sensors[x].name.lower() for x in ids):   # an alarm needs the buzzer (3 Dec: it was missing)
            buzzer = next((x for x, sn in kb.k.sensors.items() if sn.name.lower().startswith("buzzer") and sn.kit_connections), None)
            if buzzer:
                ids = [*ids, buzzer][:4]
        state.sensor = ids[0]
        state.all_mode = all_at_once
        notes = kb.build_notes(ids)
        short = [f"the {kb.k.sensors[x].name.split(' (')[0]}" for x in ids]
        names = short[0] if len(short) == 1 else ", ".join(short[:-1]) + " and " + short[-1]
        intro = (f"Here are all the steps, in one go. You can build this with {names}:" if all_at_once
                 else f"Great idea! You can build this with {names}. Here's how, step by step:")
        if all_at_once:
            notes += ("\n\nThe student wants ALL the steps at once, not step by step: after each block name write ONE short sentence (up to 16 words) saying what to do. "
                      "Do not end with an offer to go step by step.")
        async for ev in self._general(p, sid, state, message, message, base, extra_note=notes + "\n\n", system=BUILD_SYSTEM, knowledge=notes,
                                      sources=[f"{kb.k.sensors[x].name} > Sensor details" for x in ids[:4]], history=False, real_steps=True, intro=intro):
            yield ev
