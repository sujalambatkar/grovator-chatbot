"""Grovator's own student questions with checked answers (knowledge/faq/*.yaml).

`match` answers only when EVERY content word of the question is in one sheet question (the same coverage rule as the sensor
templates: a wrong canned answer is worse than a model call). `related` finds the nearest entries for a looser wording; they
go to the model as notes."""
import re

from knowledge.models import FaqEntry

_STOP = frozenset(
    "a an the i me my mine we us our you your it its this that these those is are was were be been am do does did doing "
    "can could would should will shall may might must to of in on at with by from as into up there here "
    "please know want just also so than then any some something".split())
_PRON = re.compile(r"\b(?:it|its|it's|they|them|this|that|these|those)\b", re.I)   # "how does it work" is not "how does Grovator work"
_WEAK = frozenset("for about out".split())   # sharing only "for" is no match ("what blocks do i need for it" vs "what is this platform used for")
_WH = frozenset("what which who where when why how".split())   # "who made it" is not "how is it made": kept for a match, ignored for notes
_FREE = frozenset("grovator platform website site use using used block blocks".split())   # never a reason to refuse a match
_SYM = (("≠", " notequal "), ("!=", " notequal "), ("≥", " atleast "), ("≤", " atmost "), ("=", " equal "), (">", " greater "), ("<", " less "))


def words(text: str) -> set[str]:
    t = text.lower().replace("’", "'")
    for a, b in _SYM:
        t = t.replace(a, b)
    t = re.sub(r"\bwhat's\b|\bwhats\b", "what", t).replace("log in", "login").replace("log out", "logout")
    out = set()
    for w in re.findall(r"[a-z0-9]+", t):
        if w in _STOP:
            continue
        if len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.add({"colour": "color"}.get(w, w))
    return out


class FaqIndex:
    def __init__(self, entries: list[FaqEntry]) -> None:
        self.entries = entries
        self._forms = [(e, words(q), bool(_PRON.search(q))) for e in entries for q in [e.q, *e.also]]

    def match(self, message: str) -> FaqEntry | None:
        q = words(message)
        core = q - _FREE
        pron = bool(_PRON.search(message))
        best, best_key = None, None
        for e, w, epron in self._forms:
            if pron and not epron:
                continue
            if not q <= (w | _FREE):
                continue
            need = w - _FREE - _WH
            shared = core & need
            if need:
                if (not (shared - _WEAK) and need - _WEAK) or len(shared) / len(need) < 0.6:
                    continue
                key = (len(shared) / len(need), -len(need))
            else:   # "what is Grovator": only free / question words, so the question must be the same
                if core - _WH or not (q & w - _WH):
                    continue
                key = (1.0, 0)
            if best_key is None or key > best_key:
                best, best_key = e, key
        return best

    def related(self, message: str, k: int = 3) -> list[FaqEntry]:
        q = words(message) - _FREE - _WH
        if not q:
            return []
        pron = bool(_PRON.search(message))
        scored = []
        for e, w, epron in self._forms:
            if pron and not epron:
                continue
            need = w - _FREE - _WH
            shared = q & need
            if need and len(shared) >= 2 and len(shared) / len(need) >= 0.5:   # one shared word ("connect it") is not enough
                scored.append((len(shared) / len(q) + len(shared) / len(need), e))
        out: list[FaqEntry] = []
        for _, e in sorted(scored, key=lambda t: -t[0]):
            if e not in out:
                out.append(e)
        return out[:k]


def render(e: FaqEntry) -> str:
    return e.a + (f"\n\n**Blocks:** {', '.join(e.blocks)}" if e.blocks else "")
