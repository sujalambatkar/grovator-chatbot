"""Route handlers: each decides whether it answers the message, and returns the event stream if so."""
import re

from app.chat.appkb import _ALL_BLOCKS, GENERAL_CUE, AppAnswer, Entities
from app.guardrails.format import mentions_wiring
from app.chat import chitchat
from app.chat.flow import about_steps, all_steps_reply, asks_to_start, refers_to_answer, step_note
from app.chat.router import Intent
from app.llm.prompts import (
    ABOUT_REPLY, ACK_REPLY, COMPARE_SYSTEM, UNDERSTOOD_REPLY, VAGUE_REPLY, YOURE_WELCOME_REPLY, CONVERSE_SYSTEM, PARTS_SYSTEM, ANSWER_SYSTEM, EXPLAIN_SYSTEM, IDEAS_SYSTEM, REWRITE_SYSTEM, PLATFORM_NOTE,
)
from app.rag.tokens import truncate_tokens

from app.chat.patterns import (
    _IT, _GENERAL_KIND, _IDEAS, _PROBLEM, _BUILD, _BUILD_ANY, _EXAMPLES, _ALL_STEPS, _COMPARE, _PLATFORM_FU, _PIN_Q, _PARTS_FIRST, _IDEAS_FOR, _PICK, _PLURAL_REF, IDEAS_NOTE, _FOLLOW_SENSOR_Q,
)
from app.chat.request import Events, Request


class RoutesMixin:
    def _app_routes(self, r: Request) -> Events | None:
        """The application-assistant routes, in priority order. THE ORDER MATTERS: the first handler that claims the message answers it."""
        for route in (self._pick_idea, self._all_at_once, self._start_from_parts, self._about_own_answer, self._one_project,
                      self._rework_previous, self._capability, self._platform_follow_up, self._recommend):
            if (reply := route(r)) is not None:
                return reply
        self._resolve_sensor_reference(r)
        if (reply := self._from_files(r)) is not None:
            return reply
        r.app_ctx = (r.ents.strong or r.recent.strong or bool(r.ents.weak)) and not (r.mentioned and not r.ents.strong)
        for route in (self._explain, self._sensor_record, self._problem, self._platform, self._general_knowledge):
            if (reply := route(r)) is not None:
                return reply
        return None

    def _small_talk(self, r: Request) -> Events | None:
        """Reactions, thanks, "who are you" and hopeless messages: fixed replies, 0 tokens."""
        p, sid, state, message, base = r.p, r.sid, r.state, r.message, r.base
        small = None
        if chitchat.is_thanks(message):
            small = YOURE_WELCOME_REPLY
        elif chitchat.is_about_me(message):
            small = ABOUT_REPLY
        elif chitchat.is_ack(message) and not (state.on_steps and chitchat.BARE_OK.fullmatch(message.strip())):
            small = UNDERSTOOD_REPLY if chitchat.is_understood(message) else ACK_REPLY
        elif chitchat.is_vague(message, bool(state.turns)):   # nothing to go on: an honest "tell me more" (3 Dec)
            small = VAGUE_REPLY
        if small:
            return self._serve_app(p, sid, state, message, AppAnswer("chitchat", small, [], grounded=True), {**base, "naive_tokens": 0}, keep_question=True, intent=Intent.smalltalk)
        return None

    def _pick_idea(self, r: Request) -> Events | None:
        """"lets start with the first one" after a list of ideas."""
        p, sid, state, message, base, ents = r.p, r.sid, r.state, r.message, r.base, r.ents
        if state.turns and not ents.sensors and _PICK.search(message) and not self.appkb.apps and self.appkb.idea_choice(state.turns[-1].assistant, message):
            return self._build_guide(p, sid, state, message, ents, base)
        return None

    def _all_at_once(self, r: Request) -> Events | None:
        """"all the steps in one go": everything at once, as the student asked."""
        p, sid, state, message, base, ents = r.p, r.sid, r.state, r.message, r.base, r.ents
        same_mode = state.all_mode and bool(re.search(r"\b(?:the )?same\b", message)) and bool(_BUILD.search(message) or _BUILD_ANY.search(message))   # "do the same for X": keeps the mode
        if (_ALL_STEPS.search(message) or same_mode) and not self.appkb.apps:   # everything at once, as the student asked
            if state.guide and not ents.sensors and not self._has_purpose(message):   # the guide already in the chat: its steps, 0 tokens
                text = all_steps_reply(state, remaining=bool(re.search(r"\b(?:remaining|rest|left)\b", message, re.I)))
                return self._serve_app(p, sid, state, message, AppAnswer("steps", text, [], grounded=True), base)
            first = ents
            if not ents.sensors and not self._has_purpose(message) and state.activity_kind == "list" and state.activity_sensors:   # after a list of parts: a first project from THOSE
                first = Entities(sensors=self._first_project(state.activity_sensors), kits=list(ents.kits))
            return self._build_guide(p, sid, state, message, first, base, all_at_once=True)
        return None

    def _start_from_parts(self, r: Request) -> Events | None:
        """"whats step 1" after a list of parts: a first mini-project from those parts."""
        p, sid, state, message, base, ents = r.p, r.sid, r.state, r.message, r.base, r.ents
        if (state.turns and not state.guide and state.activity_kind == "list" and state.activity_sensors and asks_to_start(message) and not ents.sensors and not _PLURAL_REF.search(message)
                and not self.appkb.apps):   # "whats step 1 to create this application" after a list of parts: a first mini-project from THOSE parts
            first = self._first_project(state.activity_sensors)
            return self._build_guide(p, sid, state, message, Entities(sensors=first, kits=list(ents.kits)), base)
        return None

    def _about_own_answer(self, r: Request) -> Events | None:
        """A follow-up about the bot's own earlier answer: the model reads the chat."""
        p, sid, state, message, base, ents = r.p, r.sid, r.state, r.message, r.base, r.ents
        if self.s.enable_converse and not _ALL_BLOCKS.search(message) and not _PARTS_FIRST.search(message) and refers_to_answer(message, state, bool(ents.sensors or ents.blocks or ents.applications or ents.kits)):
            # "what is the first step", "done next", "why", "explain that again": about the bot's OWN answers, so the model reads the chat (chat/flow.py)
            facts = self._focus_facts(state, wiring=mentions_wiring(message))
            stepping = about_steps(message, state)   # only a message ABOUT the steps gets the STEP NOTE and the progress bar
            return self._general(p, sid, state, message, message, base, extra_note=(step_note(message, state) if stepping else "") + (f"KIT FACTS:\n{facts}\n\n" if facts else ""),
                                          system=CONVERSE_SYSTEM, converse=True, knowledge=facts, stepping=stepping)
        return None

    def _one_project(self, r: Request) -> Events | None:
        """One project, step by step."""
        p, sid, state, message, base, ents = r.p, r.sid, r.state, r.message, r.base, r.ents
        if (_BUILD.search(message) or _BUILD_ANY.search(message)) and not _EXAMPLES.search(message) and not self.appkb.apps and not (_PARTS_FIRST.search(message) and not ents.sensors):   # one project, step by step: parts, connections and blocks from the files
            return self._build_guide(p, sid, state, message, ents, base)
        return None

    def _rework_previous(self, r: Request) -> Events | None:
        """"simplify it", "give me an example": the previous answer reworked."""
        p, sid, state, message, base, ents, app_recent = r.p, r.sid, r.state, r.message, r.base, r.ents, r.recent
        if self.appkb.is_rewrite_request(message, ents) and not self.appkb.explain_target(message, ents, app_recent):
            # "simplify it", "explain that again", "give me an example": the PREVIOUS ANSWER reworked; never a fresh search, never the open page
            if not state.turns:
                ask_first = AppAnswer("clarify", "Tell me what you would like me to explain or simplify. Ask a question first, then I can make it simpler, shorter or add an example.", [], grounded=False)
                return self._serve_app(p, sid, state, message, ask_first, base)
            prev = state.turns[-1].assistant
            many = bool(re.search(r"\bsome\b|\bexamples\b|\bfew\b|\bseveral\b", message, re.I)) and not re.search(r"\b(?:another|one more|a new|one)\b", message, re.I)
            one = (("\n\nThe student wants SEVERAL examples of this topic: give exactly 3 short, different examples as a numbered list (one or two sentences each) under a first line "
                    "\"Here are 3 examples:\". Do not repeat the explanation." if many else
                    "\n\nThe student wants ONE new example of this topic: give only that example in 2 to 4 short sentences, different from the "
                    "examples already given. Do not repeat the explanation.") if self.appkb.is_example_request(message) else "")
            return self._general(p, sid, state, message, message, base, extra_note="PREVIOUS ANSWER:\n" + truncate_tokens(prev, 700) + one + "\n\n",
                                          system=REWRITE_SYSTEM, no_wiring=not mentions_wiring(prev), prev_in_note=True)
        return None

    def _capability(self, r: Request) -> Events | None:
        """"which sensors measure distance": from each sensor's own description."""
        p, sid, state, message, base = r.p, r.sid, r.state, r.message, r.base
        cap = self.appkb.capability(message)
        if cap:   # "which sensors out of these measure distance": from each sensor's own description, never the last sensor of a list
            what, found = cap
            if found:
                return self._serve_app(p, sid, state, message, self.appkb.capability_answer(what, found), base)
            parts = self.appkb.part_names()   # nothing in the descriptions ("how far something is"): the model picks from the kit's parts
            return self._general(p, sid, state, message, message, base, system=ANSWER_SYSTEM, knowledge=parts, sources=["Grovator kit parts list"],
                                          extra_note=f"KIT PARTS: {parts}\n\nName only the kit parts from this list that can do what is asked, one line each "
                                                     "with what it does. If none can, say that no kit part does it.\n\n", no_pins=True)
        return None

    def _platform_follow_up(self, r: Request) -> Events | None:
        """A follow-up that is still about Grovator."""
        p, sid, state, message, base, ents = r.p, r.sid, r.state, r.message, r.base, r.ents
        if state.turns and not ents.sensors and _PLATFORM_FU.search(message) and self.appkb.is_platform_question(state.turns[-1].user, Entities()):   # still about Grovator
            return self._general(p, sid, state, message, message, base, extra_note=PLATFORM_NOTE + "\n\n")
        return None

    def _recommend(self, r: Request) -> Events | None:
        """"which is better for ...": a recommendation from the kit's parts."""
        p, sid, state, message, base, ents = r.p, r.sid, r.state, r.message, r.base, r.ents
        if _COMPARE.search(message) and not ents.blocks and not self.appkb.apps:   # a recommendation from the kit's parts (3 Dec)
            cand = list(dict.fromkeys([*ents.sensors, *self.appkb.sensors_for_project(message)]))[:3]
            parts = self.appkb.part_names()
            rec = self.appkb.sensor_record_text(cand, [], wiring=False, limit=3, blocks=False) if cand else ""
            return self._general(p, sid, state, message, message, base, extra_note="KIT PARTS: " + parts + "\n\n" + (rec + "\n\n" if rec else ""),
                                          system=COMPARE_SYSTEM, knowledge=parts + "\n" + rec, sources=["Grovator kit parts list"], no_pins=True)
        return None

    def _resolve_sensor_reference(self, r: Request) -> None:
        """Decide which sensor "it" / "VCC" / "the sensor" means, and remember the sensor now being discussed."""
        state, message, ents, mentioned = r.state, r.message, r.ents, r.mentioned
        # a general concept question ("what are pins?") names no sensor; "it" / "VCC" / "the sensor" mean the sensor the student was just talking about
        concept_q = bool(GENERAL_CUE.search(message)) and not re.search(r"\b(?:this|these|it|its|here|that one|the (?:sensor|module|device)|vcc|gnd|data|signal|trig|echo|sda|scl|tx|rx)\b", message, re.I)   # "what does the DATA pin do" is about the sensor in focus
        names_thing = bool(ents.sensors or ((ents.blocks or ents.applications) and not _PIN_Q.search(message)))   # "the DATA pin" may look like a block title, it is still about the sensor in focus   # a kit alone ("connect it to the esp32 kit") still needs the sensor
        if not mentioned and not names_thing and not concept_q and _FOLLOW_SENSOR_Q.search(message) and not re.search(r"\brules?\b|\bwhich sensors\b", message, re.I) and not _PARTS_FIRST.search(message):
            last = self._last_sensor(state)
            if last:
                ents = Entities(sensors=[last], kits=list(ents.kits))
        elif ents.sensors and _IT.search(message):
            last = self._last_sensor(state)   # "can I use it with the buzzer": it (the flame sensor) AND the buzzer
            if last and last not in ents.sensors:
                ents = Entities(sensors=[last, *ents.sensors], kits=list(ents.kits), blocks=list(ents.blocks))
        if ents.sensors:
            state.sensor = ents.sensors[0]
        elif ents.blocks or ents.applications or self.appkb.names_sheet_block(message):
            state.sensor = "-"   # the chat moved on to a block / lesson: "it" is no longer the sensor (and not an older one either)
        r.ents = ents

    def _with_record(self, ents: Entities) -> list[str]:
        """The named sensors that have a kit record."""
        return [x for x in ents.sensors if x in self.appkb.k.sensors and self.appkb.k.sensors[x].kit_connections]

    def _from_files(self, r: Request) -> Events | None:
        """Wiring tables, block order, FAQ, "not documented yet": built from the files, 0 tokens."""
        p, sid, state, message, base, ents, app_recent, mentioned = r.p, r.sid, r.state, r.message, r.base, r.ents, r.recent, r.mentioned
        simple = len(message.split()) <= 40   # a long, rambling message is not a template question: the model reads it
        several = self._several_sensors(message, ents, app_recent) if simple and len(dict.fromkeys(ents.sensors)) >= 2 else None   # "connect the soil sensor AND the pump": every device
        faq_ans = self.appkb.faq_answer(message, ents) if simple else None   # Grovator's own question sheets (knowledge/faq)
        r.faq_note = faq_note = "" if faq_ans else self.appkb.faq_note(message, ents)
        ans = self.appkb.hazard_answer(message, ents) or faq_ans or (None if faq_note else self.appkb.editor_howto(message, ents)) or several or (self.appkb.answer(message, ents, app_recent, hw_named=bool(mentioned), page_only=not mentioned) if simple else None)  # a gateway device page is open: its questions are about that device unless the application is named
        if not ans and state.turns and simple:
            ans = self.appkb.follow_up(message, state.turns[-1].user)   # "explain those blocks" after a block answer
        if ans:  # wiring tables, block order, code, thresholds, "not documented yet": built from the files, 0 tokens
            return self._serve_app(p, sid, state, message, ans, base)
        return None

    def _explain(self, r: Request) -> Events | None:
        """"how does it measure / the formula": principle and worked example, never wiring."""
        p, sid, state, message, base, ents, app_recent = r.p, r.sid, r.state, r.message, r.base, r.ents, r.recent
        target = self.appkb.explain_target(message, ents, app_recent)
        if target:   # "how does it measure / the formula / in centimetres": principle + formula + worked example, never wiring
            return self._general(p, sid, state, message, message, base, extra_note=self.appkb.explain_notes(target) + "\n\n", system=EXPLAIN_SYSTEM, no_wiring=True)
        return None

    def _sensor_record(self, r: Request) -> Events | None:
        """A named sensor no template may answer: the model gets that sensor's record as context."""
        p, sid, state, message, base, ents = r.p, r.sid, r.state, r.message, r.base, r.ents
        named_rec, faq_note = self._with_record(r.ents), r.faq_note
        if named_rec and not self.appkb.apps and not self.appkb.is_platform_question(message, ents):
            ideas = bool(_IDEAS.search(message)) and not self.appkb.record_wants_wiring(message, ents)
            wiring = not ideas and self.appkb.record_wants_wiring(message, ents)
            limit = 4 if ideas else 2   # "what can I build with a flame sensor, a buzzer and a servo": every sensor named, its "what it is" only
            rec = self.appkb.sensor_record_text(named_rec, ents.kits, wiring=wiring, limit=limit, blocks=not ideas)
            ask_note = "" if wiring or ideas else "Answer what was asked, with no wiring, pins or connections.\n\n"
            if ideas:
                ask_note += IDEAS_NOTE
            elif _GENERAL_KIND.search(message):   # uses / how it works / made of / advantages: general knowledge about this kind of sensor
                ask_note += ("This asks general knowledge about this kind of sensor: answer it from general knowledge in simple words, 2 to 4 "
                             "sentences or bullets. The record is only for kit facts; do not say it is missing from the record.\n\n")
            # a question about a named sensor that no template may answer (qualified, "can I use it for...", "what is it used for"): the model gets that
            # sensor's record as its context, not a keyword-retrieved page
            return self._general(p, sid, state, message, message, base, extra_note=(ask_note + "CONTEXT:\n" + rec + "\n\n" if ideas else "CONTEXT:\n" + rec + "\n\n" + faq_note + ask_note),
                                          system=ANSWER_SYSTEM, knowledge=rec, no_wiring=not wiring and not ideas, no_pins=ideas,
                                          sources=[f"{self.appkb.k.sensors[x].name} > Sensor details" for x in named_rec[:limit]])
        return None

    def _problem(self, r: Request) -> Events | None:
        """A real-world problem with no sensor named: the model picks the kit's parts."""
        p, sid, state, message, base, ents = r.p, r.sid, r.state, r.message, r.base, r.ents
        named_rec = self._with_record(r.ents)
        if not named_rec and not ents.blocks and not ents.applications and (_PROBLEM.search(message) or _PARTS_FIRST.search(message) or _IDEAS_FOR.search(message) or self.appkb.purpose_list_q(message)) and not self.appkb.is_platform_question(message, ents):
            state.topic = " ".join(message.split())[:200]   # the problem the chat is about, for the whole chat
            # "agriculture wastes too much water, what to do?": the model picks the kit's parts that fit and gives short application ideas
            # (embeddings ranked the right sensor 33rd for "parking", so the whole compact parts list goes in: ~165 tokens)
            parts = self.appkb.part_names()
            want_parts = bool(_PARTS_FIRST.search(message) or self.appkb.purpose_list_q(message))
            return self._general(p, sid, state, message, message, base, extra_note="KIT PARTS: " + parts + "\n\n",
                                          system=PARTS_SYSTEM if want_parts else IDEAS_SYSTEM, knowledge=parts, sources=["Grovator kit parts list"], no_pins=True)
        return None

    def _platform(self, r: Request) -> Events | None:
        """"tell me about Grovator" and questions close to an FAQ entry."""
        p, sid, state, message, base, ents = r.p, r.sid, r.state, r.message, r.base, r.ents
        faq_note = r.faq_note
        if faq_note or self.appkb.is_platform_question(message, ents):   # "tell me about Grovator": the platform, never the open page
            note = (PLATFORM_NOTE + "\n\n" if self.appkb.is_platform_question(message, ents) else "") + faq_note
            return self._general(p, sid, state, message, message, base, extra_note=note)
        return None

    def _general_knowledge(self, r: Request) -> Events | None:
        """"what is SpO2?": model knowledge in simple words."""
        p, sid, state, message, base, ents, mentioned = r.p, r.sid, r.state, r.message, r.base, r.ents, r.mentioned
        if self.appkb.is_general(message, ents, bool(mentioned)) or self.appkb.is_phenomenon_question(message, ents):  # "what is SpO2?": model knowledge, simple words
            return self._general(p, sid, state, message, message, base)
        return None
