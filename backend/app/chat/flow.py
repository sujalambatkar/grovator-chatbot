"""Follow-ups that refer to the bot's OWN earlier answer ("what is the first step", "done next", "why", "explain that again").

These are not questions a rule can answer: the model has to read the chat. `refers_to_answer` finds them (short, no sensor / block / kit named);
`step_note` keeps the tutoring state (which step of the build guide the student is on) in code, so the step text the model explains is the real one.
"""
import re

from app.memory.session import SessionState

_SMALLTALK = re.compile(r"^\W*(?:hi+|hello+|hey+|thanks?|thank you|thx|ty|bye|good ?bye|cool|nice|great|awesome|wow|lol|got it|i see)\W*$", re.I)
REFER = re.compile(
    r"\bwhere (?:are|is) (?:the )?(?:other|others|rest|remaining)\b|\b(?:the )?other (?:\d|two|three|ones)\b|\b(?:the )?(?:rest|others|remaining)(?: of them| ideas| examples| ones| steps)?\b(?=\W*$)|\byou said (?:\d|two|three)\b"
    r"|\bwhat (?:has|does|did) (?:it|that|this)\b[^?.!]{0,30}\b(?:to do with|related to|got to do)\b|\bhow (?:is|does) (?:it|that|this) (?:related|connect|connected) to\b|\bwhy (?:did you|are we|are you) (?:use|using|choose|choosing|pick|picking)\b"
    r"|\b(?:again|repeat|once more|(?:first|second|third|next|previous|last|final) step|steps?\s*\d+|step (?:one|two|three|four|five|six)|next|done|finished|completed|did it|i did|what now|what else"
    r"|and then|then what|after (?:that|this)|go on|continue|keep going|go back|previous|before that|earlier|above|you said|you told|you mentioned|that|those|these|this one|the (?:first|second|third|last) (?:one|idea|part)"
    r"|explain|more (?:detail|details|info)|tell me more|why|how come|what do you mean|not clear|i don'?t understand|confused|stuck|doesn'?t work|not working|didn'?t work|error|ok(?:ay)?|yes|yeah|no|sure|then)\b", re.I)
MAX_WORDS = 14
# a NEW goal ("okay lets build parking helper") is not a reference to the last answer, even though it starts with "okay" (3 Dec)
_NEW_GOAL = re.compile(r"\b(?:let'?s|lets|i want to|i wanna|can we|help me|i need to)\s+(?:build|make|create|design|do|start)\b\s+(?!with\b|the first\b|the second\b|step\b|next\b|it\b|this\b|that\b|one\b|again\b)", re.I)
_STEPISH = re.compile(r"\bstep\s*\d|\b(?:first|second|third) one\b|\bnext step\b", re.I)


def is_followup_text(message: str) -> bool:
    """The wording alone ("yes done whats the next step"): short, points back, and states no new goal. It is never "the student's real question"."""
    words = message.split()
    if _NEW_GOAL.search(message) and not _STEPISH.search(message):
        return False
    return bool(words and len(words) <= MAX_WORDS and not _SMALLTALK.match(message) and REFER.search(message))


def refers_to_answer(message: str, state: SessionState, names_something: bool) -> bool:
    """A short message in a running chat that names no sensor / block / kit and points back at what was just said."""
    words = message.split()
    if _NEW_GOAL.search(message) and not _STEPISH.search(message):
        return False
    return bool(state.turns and words and len(words) <= MAX_WORDS and not names_something and not _SMALLTALK.match(message) and REFER.search(message))


_STEP = re.compile(r"^\s*(?:\*\*)?(\d{1,2})[.)]\s+(.+?)\s*$")
_TEST = re.compile(r"^\W*\**Test\**[:\s]+(.+?)\s*$", re.I)


def numbered_steps(answer: str, min_steps: int = 3) -> list[str]:
    """The steps of a build guide: its numbered lines (block steps), then its Test line. Fewer than `min_steps` numbered lines is not a guide."""
    steps, test = [], ""
    lines = answer.split("\n")
    for i, ln in enumerate(lines):
        m = _STEP.match(ln)
        if m:
            steps.append(re.sub(r"\*\*", "", m.group(2)).strip())
            continue
        t = _TEST.match(ln)
        if t:   # "**Test** text" on one line, or "**Test**" with its text on the next line (chat/format.structure)
            body = t.group(1)
            test = "Test: " + re.sub(r"\*\*", "", body).strip()
        elif re.match(r"^\W*\**Test\**:?\s*$", ln, re.I):
            nxt = next((x for x in lines[i + 1:] if x.strip()), "")
            if nxt:
                test = "Test: " + re.sub(r"\*\*", "", nxt).strip()
    if len(steps) < min_steps:
        return []
    return steps + ([test] if test else [])


_WORD_NUM = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "first": 1, "second": 2, "third": 3, "fourth": 4, "fifth": 5}
_NUM = re.compile(r"\bsteps?\s*(\d{1,2})\b|\bstep (one|two|three|four|five|six|seven|eight|nine)\b|\b(first|second|third|fourth|fifth) step\b", re.I)
_FIRST = re.compile(r"\b(?:where|how) (?:do|should|can) (?:i|we) (?:start|begin)\b|\bstart (?:the )?(?:project|guide|steps?)\b", re.I)
_PREV = re.compile(r"\b(?:previous|go back|back to|before that|last step)\b", re.I)
_NEXT = re.compile(r"\b(?:next|done|finished|completed|did (?:it|that)|i did|after (?:that|this)|then what|what now|go on|continue|keep going|and then)\b", re.I)


# Does this message talk about the STEPS? (3 Dec: "explain with an example" after a fact answer got "Step 1 of 8" from a guide built much earlier.)
# Explicit step words always count (a student may ask a side question and come back with "done, next"); soft words only right after a guide / step answer.
_STEP_EXPLICIT = re.compile(r"\bsteps?\s*(?:\d|one\b|two\b|three\b|four\b|five\b|six\b|seven\b|eight\b)|\b(?:first|second|third|next|previous|last|final) step\b|\b(?:done|finished|completed)\b|\bdid (?:it|that)\b|\bi did\b"
                            r"|\bnext\b|\bgo back\b|\bwhat now\b|\bwhat do i do (?:first|now)\b|\bcontinue\b|\bkeep going\b|\bgo on\b|\bafter (?:that|this)\b|\band then\b|\bthen what\b|\bwhere (?:do|should) (?:i|we) (?:start|begin)\b", re.I)
_STEP_SOFT = re.compile(r"\bstuck\b|\bnot working\b|doesn'?t work|didn'?t work|\berror\b|\bwhat if\b|\bhelp\b|\bwrong\b|\b(?:ok(?:ay)?|yes|yeah|sure|got it)\b$", re.I)


def about_steps(message: str, state: SessionState) -> bool:
    """True when a guide exists and this message is about its steps."""
    if not state.guide:
        return False
    if _STEP_EXPLICIT.search(message):
        return True
    return state.on_steps and bool(_STEP_SOFT.search(message.strip()))


def step_note(message: str, state: SessionState) -> str:
    """Moves `state.step` for this message and returns the STEP NOTE for the model ("" when the chat has no guide)."""
    k = len(state.guide)
    if not k:
        return ""
    m = _NUM.search(message)
    if m:
        raw = (m.group(1) or m.group(2) or m.group(3)).lower()
        n = int(raw) if raw.isdigit() else _WORD_NUM[raw]
    elif _PREV.search(message):
        n = max(1, (state.step or 1) - 1)
    elif _FIRST.search(message):
        n = 1
    elif _NEXT.search(message):
        n = (state.step or 0) + 1
    else:
        n = state.step or 1
    if n > k:
        state.step = k
        return f"STEP NOTE: the student has finished all {k} steps of your guide. Congratulate them briefly and suggest testing and improving it.\n\n"
    n = max(1, n)
    state.step = n
    nxt = f" The next step is: {state.guide[n].rstrip('.')}." if n < k else " This is the last step."
    cur = state.guide[n - 1].rstrip(".")
    return f"STEP NOTE: the student is on step {n} of {k} of your guide. Step {n}: {cur}.{nxt}\n\n"


# ---- ONE record of what the chat is working on, filled from the bot's own answer (3 Dec: parking guide stayed active over a smart-home chat) ----
_PARTS_HDR = re.compile(r"\*\*(?:Parts and wiring|Blocks)\*\*", re.I)
_ITEM = re.compile(r"^\s*(?:\d{1,2}[.)]|[-*\u2022])\s+\S")


def update_activity(state: SessionState, message: str, answer: str, sensors_in, new_topic: bool) -> None:
    """After an answer. A build guide (Parts / Blocks headings + numbered steps) becomes the activity, even a cut one. A list of ideas / parts for a
    problem (`new_topic`) replaces it too and clears the steps. Anything else (a fact, a card, a step explanation) leaves it alone.
    `sensors_in(text)` -> the kit sensor ids named in a text, in order."""
    lines = answer.split("\n")
    numbered = sum(1 for ln in lines if _STEP.match(ln))
    if _PARTS_HDR.search(answer) and numbered >= 1:
        ids = list(dict.fromkeys(sensors_in(answer)))[:3]
        state.guide, state.step = numbered_steps(answer, 1), 0
        state.activity_kind, state.activity_sensors = "guide", ids
        state.on_steps = True
        if ids:
            state.sensor = ids[0]
        return
    items = [ln for ln in lines if _ITEM.match(ln)]
    if new_topic and len(items) >= 3:
        ids = list(dict.fromkeys(x for ln in items for x in sensors_in(ln)))[:8]
        if ids:
            state.guide, state.step = [], 0
            state.activity_kind, state.activity_sensors = "list", ids
            state.sensor = ids[0] if len(ids) == 1 else "-"   # a list of parts is not "the sensor we are on"
            state.topic = " ".join(message.split())[:200]


_START_Q = re.compile(r"\bsteps?\s*(?:1|one)\b|\bfirst step\b|\bhow (?:do|can|should|would) (?:i|we) (?:start|begin)\b|\bwhere (?:do|should|can) (?:i|we) (?:start|begin)\b"
                      r"|\bwhat(?:'?s| is)? (?:the )?(?:step|first)\b|\blet'?s (?:start|begin)\b|\bwhat do i do (?:first|now)\b", re.I)


def asks_to_start(message: str) -> bool:
    return bool(_START_Q.search(message))


_DEFLECT = re.compile(r"\bdon'?t have (?:the )?(?:next )?steps\b|\bguide has the parts list\b|\bdoesn'?t include what to do\b|\bi don'?t have that (?:detail|information)(?: yet)?\b", re.I)


def deflects_from_guide(answer: str) -> bool:
    """"I don't have the next steps" while the bot's own guide is in the chat: an unhelpful short answer, never a real one that merely lacks one pin."""
    return bool(_DEFLECT.search(answer)) and len(answer.split()) < 45


def is_repeat_of(new: str, old: str) -> bool:
    """The same answer again (3 Dec: "done" four times gave the If block four times)."""
    a, b = {w for w in re.findall(r"[a-z]{3,}", new.lower())}, {w for w in re.findall(r"[a-z]{3,}", old.lower())}
    return bool(a and b) and len(a & b) / len(a | b) >= 0.75


def step_reply(state: SessionState) -> str:
    """The step the student is on, straight from the guide, when the model deflected."""
    k, n = len(state.guide), max(1, state.step)
    if not k:
        return ""
    if state.step > k:
        n = k
    title, _, desc = state.guide[n - 1].partition(": ")
    body = f"\n- Do: {desc.rstrip('.')}." if desc else ""
    return f"**Step {n} of {k}: {title}**\n{body}\n\nSay \"done\" when you're ready for the next step."


LOOP_REPLY = "I think I just told you that. Which block did you add last? Tell me and I'll give you the next step."


def all_steps_reply(state: SessionState, remaining: bool) -> str:
    """"give me all the steps" / "all the remaining steps" with a guide in the chat: its steps in one answer, from the guide, 0 tokens."""
    k = len(state.guide)
    if not k:
        return ""
    start = state.step + 1 if remaining and state.step >= 1 else 1
    if start > k:
        return "You have already done every step. Want to test it, or change something?"
    test = ""
    lines = []
    for i in range(start, k + 1):
        title, _, desc = state.guide[i - 1].partition(": ")
        if title.strip().lower() == "test":
            test = desc.strip()
            continue
        item = f"**{title}**: {desc}" if desc else f"**{title}**"
        lines.append(f"{i}. {item}" if start == 1 else f"- **Step {i}**: {item}")
    head = "Here are all the steps, in one go:" if start == 1 else f"Here are the remaining steps, from step {start}:"
    return head + "\n\n" + "\n".join(lines) + (f"\n\n**Test**\n{test}" if test else "")


# ---- common misspellings of question words and kit words, fixed before routing (3 Dec: "wehre can i use it" got a refusal) ----
_TYPOS = {
    "wehre": "where", "wher": "where", "whre": "where", "waht": "what", "wat": "what", "whta": "what", "hwo": "how", "hw": "how", "wich": "which", "whihc": "which", "whcih": "which",
    "teh": "the", "hte": "the", "adn": "and", "nad": "and", "taht": "that", "abuot": "about", "aobut": "about", "whta's": "what's",
    "gorvator": "grovator", "grovater": "grovator", "grvator": "grovator", "grovtor": "grovator", "grovatar": "grovator",
    "sensro": "sensor", "sesnor": "sensor", "senser": "sensor", "senosr": "sensor", "sensors": "sensors", "sensrs": "sensors", "sesnors": "sensors", "sensers": "sensors",
    "ultrasoinc": "ultrasonic", "ultrsonic": "ultrasonic", "ultasonic": "ultrasonic", "ultrasonc": "ultrasonic", "ultrasnoic": "ultrasonic",
    "buzer": "buzzer", "bluzzer": "buzzer", "buzzr": "buzzer", "buzzor": "buzzer",
    "blcok": "block", "blcoks": "blocks", "bloks": "blocks", "blok": "block", "bolcks": "blocks", "bloack": "block",
    "exmaple": "example", "exampel": "example", "exmaples": "examples", "exampels": "examples", "explian": "explain", "explan": "explain", "explaine": "explain",
    "conect": "connect", "connet": "connect", "connnect": "connect", "conection": "connection", "conections": "connections", "connetion": "connection",
    "wirre": "wire", "wiering": "wiring", "wirring": "wiring", "wirng": "wiring",
    "diffrence": "difference", "differnce": "difference", "diffrent": "different", "differnt": "different",
    "temprature": "temperature", "temperture": "temperature", "tempurature": "temperature", "humidty": "humidity",
    "distence": "distance", "disatnce": "distance", "mnay": "many", "mny": "many", "usefull": "useful", "projet": "project", "porject": "project", "proejct": "project",
}
_TYPO_RE = re.compile(r"\b(" + "|".join(re.escape(k) for k in sorted(_TYPOS, key=len, reverse=True) if _TYPOS[k] != k) + r")\b", re.I)
_DOSE = re.compile(r"\b(how|what|why|where|when) dose\b", re.I)


def normalize_typos(text: str) -> str:
    """Whole-word fixes for frequent misspellings; correct text is returned unchanged."""
    def fix(m: re.Match) -> str:
        w = m.group(0)
        r = _TYPOS[w.lower()]
        return r[:1].upper() + r[1:] if w[:1].isupper() else r
    return _DOSE.sub(lambda m: f"{m.group(1)} does", _TYPO_RE.sub(fix, text))
