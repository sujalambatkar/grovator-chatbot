"""What kind of question is this (rewrite, explain, example, platform, FAQ)."""
import re
from app.chat.faq import render as render_faq
from app.chat.appkb.common import (
    norm, Entities, AppAnswer, _WIRING, _NEEDS_WIRING, _CALC_Q, _REWRITE_Q, _EXAMPLE_FU, GENERAL_CUE, GENERAL_TOPIC,
)


class QuestionsMixin:
    _NOT_PHENOMENON = frozenset("sensor sensors module modules kit board controller gateway display motor pump input output analog digital block blocks code program "
                                "pins wires wire wiring connect connection application project lesson ground power supply".split())

    def is_rewrite_request(self, message: str, e: Entities) -> bool:
        """"simplify it", "explain that again", "give me an example", "shorter please": the student wants the PREVIOUS ANSWER reworked.
        Only short messages that name nothing new (no sensor, kit, block, wiring)."""
        if e.strong or e.sensors or len(message.split()) > 12:
            return False
        if re.search(r"\b(?:connect\w*|wir(?:e|ing)|pins?|blocks?|code|gpio)\b", message, re.I):
            return False
        return bool(_REWRITE_Q.search(message) or (_EXAMPLE_FU.search(message) and not re.fullmatch(r"\W*(?:one|an?|any|some|more)\W*", message, re.I)))

    def explain_target(self, message: str, e: Entities, recent: Entities) -> str | None:
        """"How does the ultrasonic sensor measure distance?", "now explain the same concept in detail and how can I read the distance in centimetres":
        the sensor whose working principle, formula and calculation is asked (from the message, or the one just discussed)."""
        if not _CALC_Q.search(message):
            return None
        if _WIRING.search(message) and not re.search(r"\bformula\b|\bcalculat\w*|\bconvert\w*|\bunits?\b|\bin detail\b|\bconcept\b|\bprinciple\b", message, re.I):
            return None   # a wiring question
        named = [x for x in e.sensors if x in self.k.sensors]
        if not named:   # "the logic of calculate distance": a block of one sensor names that sensor
            m = norm(message)
            named = list(dict.fromkeys(b.sensor for b in self._sheet if b.sensor and len(norm(b.title.split(" (")[0])) >= 8
                                       and norm(b.title.split(" (")[0]) in m))
        if not named and re.search(r"\b(?:same|that|it|this|those|concept|sensor)\b", message, re.I):
            named = [x for x in recent.sensors if x in self.k.sensors]
        named = [x for x in named if self.k.sensors[x].working or self.k.sensors[x].description]
        return named[0] if named else None

    @staticmethod
    def is_example_request(message: str) -> bool:
        """"example", "give one example", "another one": one new example of the previous answer, not the whole answer again."""
        return bool(_EXAMPLE_FU.search(message))

    def record_wants_wiring(self, message: str, e: Entities) -> bool:
        """Does the model need the wiring rows of the sensor record? Not for "Alcohol sensor" (a bare name) or "what is it used for /
        give an example of its usage" (unless the question also asks about pins or wiring)."""
        if self.is_bare_name(message, e):
            return False
        return bool(_WIRING.search(message) or _NEEDS_WIRING.search(message))

    def faq_answer(self, message: str, e: Entities) -> AppAnswer | None:
        """A question Grovator's own question sheets cover word for word: that sheet answer, 0 tokens."""
        m = self.faq.match(message)
        if m is None or self._other_sensor(m, e):
            return None
        return AppAnswer("faq", render_faq(m), [f"Grovator FAQ > {m.id}"])

    def faq_note(self, message: str, e: Entities) -> str:
        """The nearest sheet answers for a looser wording, as notes for the model (never one about a different sensor)."""
        rel = [x for x in self.faq.related(message) if not self._other_sensor(x, e)]
        if not rel:
            return ""
        lines = [f"- Q: {x.q}\n  A: {x.a}" + (f"\n  Blocks: {'; '.join(x.blocks)}" if x.blocks else "") for x in rel]
        return ("GROVATOR FAQ (Grovator's own answers: use the ones that answer the question, ignore the rest, keep block names exactly as written):\n"
                + "\n".join(lines) + "\n\n")

    def _other_sensor(self, entry, e: Entities) -> bool:
        """The student names a sensor this entry is not about ("read a flame sensor" vs the IR sensor entry)."""
        named = set(self.detect(entry.q + " " + " ".join(entry.blocks)).sensors)
        return bool(named and set(e.sensors) - named)

    def is_platform_question(self, message: str, e: Entities) -> bool:
        """"Tell me about Grovator", "what is this platform?": about the platform itself, not a sensor, kit or page."""
        if e.strong or e.sensors or e.kits:
            return False
        if re.search(r"\b(?:connect\w*|wir(?:e|ing)|pins?|blocks?|code|sensors?|kit)\b", message, re.I):
            return False
        return bool(re.search(r"\bgrovator\b|\b(?:this|the) (?:platform|course|website|app|application)\b", message, re.I)
                    and re.search(r"\b(?:tell me about|what(?:'s| is)|who|explain|describe|about|introduce|what can i|how does|how do (?:i|we) use)\b", message, re.I))

    def is_phenomenon_question(self, message: str, e: Entities) -> bool:
        """"What is alcohol?", "what is soil?": a question about the substance or physical quantity a sensor measures, NOT about the sensor.
        Answered from general knowledge, never with the sensor's own description."""
        if e.strong or not GENERAL_CUE.search(message):
            return False
        if re.search(r"\b(?:sensors?|modules?|devices?|kits?|boards?|controllers?|gateway|connect\w*|wir(?:e|ing)|pins?|blocks?|this|these|it|its|here|page|lesson|project|application)\b", message, re.I):
            return False
        words = {w for w in norm(message).split() if len(w) >= 4}
        names = {w for s in self.k.sensors.values() for al in [s.name, *s.aliases] for w in norm(al).split() if len(w) >= 4} - self._NOT_PHENOMENON
        return bool(words & names)

    def is_general(self, message: str, e: Entities, hw_named: bool) -> bool:
        """A "what is X / how does X work" question about a technology: answered from model knowledge in student language."""
        if e.strong or not (GENERAL_CUE.search(message) and GENERAL_TOPIC.search(message)):
            return False
        # a comparison of two ideas ("difference between a sensor and an LED") is general knowledge even when a gateway device is named
        return not hw_named or bool(re.search(r"\bdifference between\b|\bversus\b|\bvs\.?\b", message, re.I))
