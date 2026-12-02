"""Understand a conversational turn BEFORE routing (2 Dec transcript: "yes all those" and "i didnt ask this" matched no route and the bot lost the thread).

`resolve(message, state)` turns a reply that only makes sense in the chat into the standalone question it stands for, in code (0 tokens):
  - "yes", "all of them", "the second one" after the bot offered choices -> the student's last real question (plus the chosen option);
  - "i didnt ask this", "that's not what i asked" -> that question again.
Anything else is returned unchanged. `note_answer` records what the bot's answer left open, so the next short reply has something to refer to.
"""
import re
from dataclasses import dataclass

from app.memory.session import SessionState

_YES = r"(?:yes+|yeah|yep|yup|ok(?:ay)?|sure|please|pls|right|correct|exactly|alright)"
_ALL = r"(?:all|both|everything|every one|each)(?: (?:of )?(?:those|them|these|the above|that|it|three|two))?"
_ORD = r"(?:the )?(?:(first|1st|second|2nd|third|3rd|last)(?: one)?|(?:option|number|no\.?) ?(\d))"
CONFIRM = re.compile(rf"^\W*(?:{_YES}[\s,!.]*)*(?:{_ALL}|go ahead|do it|sounds good|that one|{_ORD})?[\s,!.]*(?:{_YES}[\s,!.]*)*$", re.I)
NOT_ASKED = re.compile(r"^\W*(?:no+[\s,!.]*|but[\s,!.]*)*(?:i )?(?:did ?n'?t|did not|never|don'?t)\s+(?:ask|say|mean|want|need)(?: (?:for )?(?:this|that|it|these|those))?\W*$"
                       r"|^\W*(?:no+[\s,!.]*)?(?:that'?s|that is|this is|thats|it'?s) not what i (?:asked|wanted|meant|said)\W*$"
                       r"|^\W*not what i (?:asked|wanted|meant)\W*$", re.I)
_ORDINAL = {"first": 0, "1st": 0, "second": 1, "2nd": 1, "third": 2, "3rd": 2, "last": -1}
_OFFER = re.compile(r"\?\s*$|\b(?:which|what) (?:one|part|would you|do you)|\bwould you like\b|\bdo you want\b|\bcould you tell me\b|\bshall i\b|\bwant me to\b", re.I)
# "yes all those" after an answer that offered nothing (a list of ideas): go through every item of that answer, never a new search (2 Dec live: the 21 gateway devices)
_QUANT = re.compile(rf"^\W*(?:{_YES}[\s,!.]*)*(?:{_ALL}|every ?one|everything)[\s,!.]*(?:{_YES}[\s,!.]*)*$", re.I)
MORE_ABOUT_ALL = "Tell me more about every item in your last answer: what each one does and which parts it uses."
# "can you repeat please", "say that again": the same answer again, word for word (2 Dec: it was rewritten as a simplification with an invented example)
REPEAT = re.compile(r"^\W*(?:(?:ok(?:ay)?|yes|so|hey|please|pls)[\s,]*)*(?:can|could|would) you (?:please )?(?:repeat|say|tell|show|give)(?: (?:me )?(?:that|it|this))?(?: (?:once more|again))?(?: please| pls)?\W*$"
                    r"|^\W*(?:please |pls )?(?:repeat|say) (?:that|it|this)?(?: again| once more)?(?: please| pls)?\W*$|^\W*(?:again|once more|one more time)(?: please| pls)?\W*$"
                    r"|^\W*(?:please |pls )?(?:repeat|say|tell|show) (?:me )?(?:that|it|this) (?:again|once more)(?: please| pls)?\W*$", re.I)
REASK_TAIL = " (I am asking again: please answer it directly.)"


@dataclass
class Resolved:
    message: str
    kind: str = ""   # "" unchanged | "confirm" | "reask"


def is_conversational(message: str) -> bool:
    """A reply that carries no question of its own ("yes all those", "i didnt ask this")."""
    return bool(message.strip()) and bool(CONFIRM.match(message) or NOT_ASKED.match(message) or REPEAT.match(message))


def resolve(message: str, state: SessionState) -> Resolved:
    if state.turns and REPEAT.match(message):
        return Resolved(state.turns[-1].assistant, "repeat")
    if not state.question:
        return Resolved(message)
    if NOT_ASKED.match(message):
        return Resolved(state.question.removesuffix(REASK_TAIL) + REASK_TAIL, "reask")
    if state.awaiting and CONFIRM.match(message) and message.strip():
        m = re.search(_ORD, message, re.I)
        if m:
            word = (m.group(1) or "").lower()
            idx = _ORDINAL.get(word) if word else (int(m.group(2)) - 1 if m.group(2) else None)
            items = [x for x in state.awaiting if x != "?"]
            if idx is not None and items:
                try:
                    return Resolved(f"{state.question} Focus on this part: {items[idx]}", "confirm")
                except IndexError:
                    pass
        return Resolved(state.question, "confirm")   # "yes", "all those": answer the open question in full
    if bool(state.question) and _QUANT.match(message):
        return Resolved(MORE_ABOUT_ALL, "confirm")
    return Resolved(message)


def note_answer(state: SessionState, message: str, answer: str) -> None:
    """After a turn: remember the real question, and what the answer left open (bullets under a closing question)."""
    from app.chat.flow import is_followup_text
    if not is_conversational(message) and not is_followup_text(message):
        state.question = " ".join(message.split())[:400]
    state.awaiting = []
    text = answer.strip()
    lines = [ln for ln in text.split("\n") if ln.strip()]
    if not lines:
        return
    q_at = next((i for i in range(len(lines) - 1, -1, -1) if _OFFER.search(lines[i]) and not re.match(r"^\s*[-*•\d]", lines[i])), None)
    if q_at is None:
        return
    items = [re.sub(r"^\s*(?:[-*•]|\d+[.)])\s*|\*\*", "", ln).strip() for ln in lines[q_at + 1:] if re.match(r"^\s*(?:[-*•]|\d+[.)])\s", ln)]
    if not items:   # the list sits BEFORE the closing question ("1. DHT11 ... 8. LCD ... Which one would you like to start with?"): the whole block, in order
        j = q_at
        while j > 0 and re.match(r"^\s*(?:[-*\u2022]|\d+[.)])\s", lines[j - 1]):
            j -= 1
        items = [re.sub(r"^\s*(?:[-*\u2022]|\d+[.)])\s*|\*\*", "", ln).strip() for ln in lines[j:q_at]]
    state.awaiting = items[:12] or ["?"]


# ---- the model step: a short follow-up the rules cannot place ("and the buzzer?", "why?", "what about the second sensor") ----
_SMALLTALK = re.compile(r"^\W*(?:hi+|hello+|hey+|thanks?|thank you|thx|ty|bye|good ?bye|cool|nice|great|awesome|wow|lol|ok(?:ay)?|got it|i see)\W*$", re.I)
_LEAD = re.compile(r"^\W*(?:and|but|so|also|then|what about|how about|why|how come|what if|which one|where|when)\b", re.I)
MAX_WORDS = 7


def needs_model(message: str, state: SessionState, names_something: bool) -> bool:
    """A short message that carries no sensor / block / kit name and continues the chat: only then is the model asked to rewrite it."""
    if not state.turns or names_something or _SMALLTALK.match(message) or is_conversational(message):
        return False
    words = message.split()
    return len(words) <= MAX_WORDS or bool(_LEAD.match(message) and len(words) <= 12)


def build_input(message: str, state: SessionState, gist) -> str:
    lines = [f"CHAT TOPIC: {state.topic}"] if state.topic else []
    for t in state.turns[-2:]:
        lines += [f"STUDENT: {' '.join(t.user.split())[:200]}", f"ASSISTANT: {gist(t.assistant)}"]
    return "\n".join(lines + [f"LAST MESSAGE: {message}"])


def parse_question(text: str, original: str) -> str:
    import json
    try:
        q = str(json.loads(text).get("question", "")).strip()
    except Exception:
        return original
    return q if 3 <= len(q) <= 300 and "\n" not in q else original
