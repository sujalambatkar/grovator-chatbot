"""Make model output readable in the chat widget: no HTML, no markdown tables.

The widget renders a small, safe markdown subset (headings, lists, **bold**, `code`). Models still like to answer with tables and
`<br>` tags, which show up as rows of pipes and angle brackets. `tidy()` rewrites them as headings and bullets before the answer is
streamed, so a student never sees raw markup.
"""
import re

_BR = re.compile(r"<\s*br\s*/?\s*>|</\s*(?:p|div|li|tr)\s*>", re.I)
_TAG = re.compile(r"</?\s*[a-zA-Z][^<>\n]{0,80}>")
_SEP = re.compile(r"^\s*\|?\s*:?-{2,}:?\s*(\|\s*:?-{2,}:?\s*)*\|?\s*$")
_STEP = re.compile(r"^\s*(?:\d{1,2}\uFE0F?\u20E3|\d{1,2}[.)])\s*")
_ROW = re.compile(r"^\s*\|.*\|\s*$")


def _cells(line: str) -> list[str]:
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _table_to_list(header: list[str], rows: list[list[str]]) -> list[str]:
    """One bold title per row (its first cell), then one bullet per remaining column. A cell with several `<br>` parts becomes several bullets."""
    out: list[str] = []
    for r in rows:
        r = r + [""] * (len(header) - len(r))
        title = re.sub(r"\s*\n\s*", " ", r[0]).strip() or "-"
        out.append(f"**{title.strip('*')}**")
        for h, cell in zip(header[1:], r[1:]):
            parts = [p.strip() for p in cell.split("\n") if p.strip()]
            if not parts:
                continue
            label = h.strip().strip("*")
            if len(parts) == 1:
                out.append(f"- **{label}:** {parts[0]}" if label else f"- {parts[0]}")
            else:  # several lines in one cell are steps: label, then a numbered list
                out.append(f"- **{label}:**" if label else "-")
                out += [f"{n}. {_STEP.sub('', p)}" for n, p in enumerate(parts, 1)]
        out.append("")
    return out


def plain_math(text: str) -> str:
    """The widget shows plain text: \\( R_{LDR} \\), \\frac{a}{b}, \\times ... become readable formulas."""
    text = re.sub(r"\\\[(.+?)\\\]", lambda m: "\n" + m.group(1).strip() + "\n", text, flags=re.S)
    text = re.sub(r"\\\((.+?)\\\)", lambda m: m.group(1).strip(), text, flags=re.S)
    text = re.sub(r"_\{([^{}]*)\}", r"_\1", text)   # subscripts first, so \frac arguments have no braces left
    text = re.sub(r"\^\{([^{}]*)\}", r"^\1", text)
    grp = r"\{((?:[^{}]|\{[^{}]*\})*)\}"   # a brace group that may hold one inner group: \frac{{echo time} \times 0.0343}{2}
    for _ in range(3):
        text = re.sub(r"\\[dt]?frac\s*" + grp + r"\s*" + grp, lambda m: "(" + re.sub(r"[{}]", "", m.group(1)).strip() + ") / (" + re.sub(r"[{}]", "", m.group(2)).strip() + ")", text)
    text = re.sub(r"\\sqrt\s*\{([^{}]*)\}", "\u221a(\\1)", text)
    for a, b in ((r"\times", "\u00d7"), (r"\cdot", "\u00b7"), (r"\approx", "\u2248"), (r"\div", "\u00f7"), (r"\pm", "\u00b1"), (r"\le", "\u2264"), (r"\ge", "\u2265"), (r"\;", " "), (r"\,", " "), (r"\left", ""), (r"\right", ""), (r"\text", ""), (r"\mathrm", ""), (r"\mu", "\u00b5"), (r"\pi", "\u03c0"), (r"\Omega", "\u03a9"), (r"\Delta", "\u0394"), (r"\quad", " ")):
        text = text.replace(a, b)
    text = re.sub(r"_\{([^{}]*)\}", r"_\1", text)
    text = re.sub(r"\^\{([^{}]*)\}", r"^\1", text)
    return re.sub(r"\{([^{}]*)\}", r"\1", text) if "\\" not in text and "$" not in text else text


def tidy(text: str) -> str:
    # <br> inside table cells must survive until the cell is split; everywhere else it is a line break
    text = text.replace("\r\n", "\n")
    lines = text.split("\n")
    out: list[str] = []
    i = 0
    while i < len(lines):
        if _ROW.match(lines[i]) and i + 1 < len(lines) and _SEP.match(lines[i + 1]):
            header = [_BR.sub("\n", c) for c in _cells(lines[i])]
            i += 2
            rows = []
            while i < len(lines) and _ROW.match(lines[i]):
                rows.append([_BR.sub("\n", c) for c in _cells(lines[i])])
                i += 1
            out += _table_to_list([re.sub(r"\s+", " ", h).strip() for h in header], rows)
            continue
        out.append(lines[i])
        i += 1
    text = plain_math("\n".join(out))
    text = re.sub(r"(?<![*\w])\*(?=\S)([^*\n]+?)(?<=\S)\*(?![*\w])", r"\1", text)   # *italic* is not rendered by the widget: show the plain word
    text = _BR.sub("\n", text)
    text = _TAG.sub("", text)
    text = re.sub(r"[ \t]+\n", "\n", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


_YN_QUESTION = re.compile(r"^\W*(?:please |so |and |but |ok |okay )*(?:do|does|did|is|are|can|could|should|will|would|must|has|have|am)\b", re.I)
_STRAY = re.compile(r"^\W*(?:yes|no)[.,:!]\s+", re.I)


_POLITE_REQUEST = re.compile(r"^\W*(?:please |so |and |but |ok |okay )*(?:can|could|would|will) you (?:please )?(?:give|show|tell|explain|list|make|write|help|repeat|send|name|describe|suggest|recommend)\b", re.I)


def is_yes_no(question: str) -> bool:
    """"Is it safe?" is yes/no; "is it digital or analog?" is a choice (30 Nov: it got "Yes. It's digital")."""
    if _POLITE_REQUEST.search(question):   # "can you give me some examples" asks for something; it is not a yes/no question
        return False
    return bool(_YN_QUESTION.search(question)) and not re.search(r"\bor\b(?!\s+not\b)", question, re.I)


_NO_INFO_AFTER = re.compile(r"^\W*(?:i (?:don'?t|do not) have|i can'?t (?:confirm|say|tell)|it'?s not documented|not documented)", re.I)


def drop_stray_verdict(question: str, text: str) -> str:
    """A "what is pressure?" answer must not start with "Yes.": the verdict is only for real yes/no questions. And a "No." / "Yes." that is
    followed by "I don't have that detail" decides nothing (3 Dec: "No. I don't have that information yet"): the verdict goes."""
    if not _STRAY.match(text):
        return text
    rest = _STRAY.sub("", text, count=1)
    if is_yes_no(question) and not _NO_INFO_AFTER.match(rest):
        return text
    return rest[:1].upper() + rest[1:]


_WIRING_WORDS = re.compile(r"\b(?:GPIO ?-?\d*|VCC|GND|VIN)\b|\b(?i:jumper wires?|breadboard|wir(?:e|es|ed|ing)|connect(?:s|ed|ing|ion|ions)?|plug(?:s|ged|ging)?|pin numbers?|pins? \d+)\b")


def mentions_wiring(text: str) -> bool:
    return bool(_WIRING_WORDS.search(text))


# idea answers may say "connect the buzzer so it beeps" (an idea, not a wiring step); pin numbers, power pins and wiring steps still go
_PIN_DETAIL = re.compile(r"\b(?:GPIO ?-?\d*|VCC|GND|VIN|TRIG|ECHO)\b|\b(?i:jumper wires?|breadboard|wiring|pin numbers?|pins? \d+|on pin\b)")


def strip_wiring(text: str, pins_only: bool = False) -> str:
    """An explanation of how a sensor measures must not drift into wiring: drop the lines / sentences that talk about pins, power or connections.
    pins_only (idea answers): only pin numbers, power pins and wiring steps go; "connect the buzzer to the alarm" stays."""
    rx = _PIN_DETAIL if pins_only else _WIRING_WORDS
    kept: list[str] = []
    for line in text.split("\n"):
        if not rx.search(line):
            kept.append(line)
            continue
        if re.match(r"^\s*(?:[-*\u2022]|\d{1,2}[.)])\s", line) or line.lstrip().startswith("#"):
            continue   # a list item or heading about wiring: drop it whole
        sents = [s for s in re.split(r"(?<=[.!?])\s+", line) if not rx.search(s)]
        if sents:
            kept.append(" ".join(sents))
    out = re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).strip()
    return out or text


# ---- an answer cut off by the token limit ends at its last complete sentence / item -----------------------------------------
_END_OK = re.compile(r"[.!?:)\]][\"'\u201d\u2019»*`]*\s*$|\*\*\s*$|`\s*$|^\s*\|.*\|\s*$")   # a quote or bold mark ends a line only after punctuation


def trim_cut_off(text: str) -> str:
    """The model hit max_tokens: drop the unfinished last line, then any heading / lead-in left without content."""
    lines = text.rstrip().split("\n")
    if lines and not _END_OK.search(lines[-1]):
        last = lines.pop()
        sents = re.split(r"(?<=[.!?])\s+", last.strip())
        if len(sents) > 1:   # keep the finished sentences of that line
            lines.append(last[: last.rfind(sents[-1])].rstrip())
    return drop_empty_tail("\n".join(lines).rstrip()) or text


# a numbered bold item is a heading only with a colon ("1. **Components needed:**"); "1. **Start**" is a block step of a build guide
_EMPTY_TAIL = re.compile(r"^\s*(?:#{1,6}\s|\*\*[^*]+\*\*:?\s*$|[-*]\s+\*\*[^*]+\*\*:?\s*$|\d+[.)]\s+\*\*[^*]+(?::\*\*|\*\*:)\s*$)")


def drop_empty_tail(text: str) -> str:
    """An item / heading / lead-in with nothing under it ("- **Safety note**", "### Steps", "Then:") is never a good last line, cut off or not."""
    lines = text.rstrip().split("\n")
    while lines and (not lines[-1].strip() or re.fullmatch(r"\s*[A-Za-z]{1,2}\s*", lines[-1]) or re.match(r"^\s*(?:[-*]|\d+[.)])\s*[*_`]*\s*$", lines[-1]) or _EMPTY_TAIL.match(lines[-1]) or lines[-1].rstrip().endswith(":")):
        lines.pop()
    return "\n".join(lines).rstrip()


# ---- arithmetic in a worked example: "34 x 30 / 2 = 510 / 2 = 255" is a halving too many ----------------------------------------
_UNIT = re.compile(r"(?<=[\d\s])(?:[A-Za-z\u00b5]+(?:/[A-Za-z\u00b5]+)+|cm|mm|km|ms|\u00b5s|us|kHz|Hz|mV|mA|V|m|s|%)\b", re.I)
_X = re.compile(r"(?<=\d)\s*x\s*(?=\d)")
_EXPR = r"\d+(?:\.\d+)?(?:\s*[\u00d7\u00f7/+]\s*\d+(?:\.\d+)?)*"
_CHAIN = re.compile(_EXPR + r"(?:\s*=\s*" + _EXPR + r")+")


def _value(expr: str) -> float | None:
    try:
        return float(eval(expr.replace("\u00d7", "*").replace("\u00f7", "/"), {"__builtins__": {}}, {}))   # only digits, spaces and + * / reach here
    except Exception:   # noqa: BLE001
        return None


def arithmetic_errors(text: str) -> list[str]:
    """Calculation chains ("a x b / 2 = c / 2 = d") whose two sides differ. Units are ignored; a chain that is correct, or not numeric, is never reported."""
    clean = _X.sub(" \u00d7 ", _UNIT.sub("", text.replace("\u2009", " ").replace(",", "")))
    bad: list[str] = []
    for m in _CHAIN.finditer(clean):
        sides = [s.strip() for s in m.group(0).split("=")]
        vals = [_value(s) for s in sides]
        for (a, va), (b, vb) in zip(zip(sides, vals), zip(sides[1:], vals[1:])):
            if va is not None and vb is not None and abs(va - vb) > max(0.01 * abs(va), 0.05):
                bad.append(f"{m.group(0)}  ({a} is {va:g}, not {b})")
                break
    return bad


# ---- the answer talks about the bot's own inputs (30 Nov: "The CONTEXT I have is cut off", "since the context I was given is empty") ----
_META_CLAUSE = re.compile(r",?\s*(?:since|because|as)\s+(?:the|my)\s+(?:context|notes|information|documents?)\b[^.?!]*", re.I)
_META_WHERE = re.compile(r"\s+(?:in|from)\s+(?:the|my)\s+(?:context|notes)\b", re.I)
_META_LEAD = re.compile(r"\b(?:based on|according to|from)\s+(?:the|my|this)\s+(?:kit'?s?\s+)?(?:information|context|notes|documents?|record)(?:\s+(?:provided|given|i have|i was given))?\s*[,:]\s*", re.I)
_META_TAIL = re.compile(r",?\s*(?:based on|according to|from)\s+(?:the|my|this)\s+(?:kit'?s?\s+)?(?:information|context|notes|documents?|record)(?:\s+(?:provided|given|i have|i was given))?(?=[.:!?])", re.I)
_META_SENTENCE = re.compile(r"\bCONTEXT\b|\b(?:the|my)\s+context\b|\bcontext\s+(?:i\b|documents?|provided|given)|\b(?:the|my)\s+notes\b|\bi was given\b"
                            r"|\bprovided\s+(?:context|information|documents?)\b|\b(?:cut off|truncated)\b[^.?!]*\b(?:context|information|notes)\b"
                            r"|\b(?:the|this|its|kit'?s?|sensor'?s?)\s+(?:[\w-]+\s+){0,3}record\b(?!\s*(?:ids?|numbers?|keys?)\b)|\b(?:information|notes|documents?|records?|details?) (?:that )?i (?:have|was given)\b", re.I)
NO_INFO_SENTENCE = "I don't have that information yet."
_POINTER = " Please ask your teacher."


# 1 Dec: students are pointed to their teacher, never to "the kit documentation / datasheet / product page"
_ELSEWHERE = re.compile(r"\b(?:documentation|docs|datasheet|data sheet|manual|product page|kit page|sensor page)\b", re.I)   # printed labels on the board are real advice
TEACHER_SENTENCE = "Please ask your teacher."


def unnumber_single(text: str) -> str:
    """A "list" with only item 1 (1 Dec: "1. **Components needed:**" and nothing after it) is not a list: drop the lone number."""
    items = re.findall(r"(?m)^\s*\d{1,2}[.)]\s", text)
    if len(items) == 1 and re.search(r"(?m)^\s*1[.)]\s", text):
        return re.sub(r"(?m)^(\s*)1[.)]\s+", r"\1", text, count=1)
    return text


def teacher_pointer(text: str) -> str:
    """A sentence that sends the student to documentation becomes "Please ask your teacher." (once per answer)."""
    if not _ELSEWHERE.search(text):
        return text
    lines, said = [], False
    for line in text.split("\n"):
        lead = re.match(r"^\s*(?:[-*\u2022]|\d{1,2}[.)])\s+", line)
        body = line[lead.end():] if lead else line
        sents = []
        for sent in re.split(r"(?<=[.!?])\s+", body):
            if _ELSEWHERE.search(sent):
                if said:
                    continue
                sent, said = TEACHER_SENTENCE, True
            elif re.search(r"\bask (?:your|the|a) teacher\b", sent, re.I):
                if said:
                    continue
                said = True
            sents.append(sent)
        if sents or not body.strip():
            lines.append((lead.group(0) if lead else "") + " ".join(sents))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def strip_meta(text: str) -> str:
    """The student sees "I don't have that information yet" and where to look, never how the prompt was built."""
    if not re.search(r"context|notes|provided|i was given|cut off|truncated|record|i have", text, re.I):
        return text
    replaced = False
    out_lines = []
    lines = [_META_TAIL.sub("", _META_LEAD.sub("", _META_WHERE.sub("", _META_CLAUSE.sub("", ln)))) for ln in text.split("\n")]
    kept = [" ".join(x for x in re.split(r"(?<=[.!?])\s+", ln) if not _META_SENTENCE.search(x)) for ln in lines]
    if len(re.findall(r"[A-Za-z]+", " ".join(kept))) >= 30:   # enough real content: the meta sentences just go
        out = "\n".join(k for k, ln in zip(kept, lines) if k.strip() or not ln.strip())
        return re.sub(r"(^|(?<=[.!?]\s)|\n)([a-z])", lambda m: m.group(1) + m.group(2).upper(), out).strip()
    for line in lines:
        parts = []
        for sent in re.split(r"(?<=[.!?])\s+", line):
            if _META_SENTENCE.search(sent):
                lead = re.match(r"^\s*(?:[-*]|\d+[.)])\s+", sent)
                sent = (lead.group(0) if lead else "") + NO_INFO_SENTENCE
                replaced = True
                if parts and parts[-1].endswith(NO_INFO_SENTENCE):
                    continue
            parts.append(sent)
        out_lines.append(" ".join(parts))
    out = "\n".join(out_lines)
    out = re.sub(r"I don't have that information yet\.\s+(?=I don't have\b)", "", out)
    out = re.sub(r"(I don't have [^.!?\n]{0,80}yet[^.!?\n]*[.!?])\s+I don't have that information yet\.", r"\1", out)
    out = re.sub(r"(^|(?<=[.!?]\s)|\n)([a-z])", lambda m: m.group(1) + m.group(2).upper(), out)
    if replaced and not re.search(r"teacher|documentation|datasheet", out, re.I):
        out = out.rstrip() + _POINTER
    return out


def renumber(text: str) -> str:
    """A numbered list with a dropped line (1, 3, 4) is numbered again (1, 2, 3)."""
    out, n, prev_num = [], 0, False
    for ln in text.split("\n"):
        m = re.match(r"^(\s*)(\d+)([.)])(\s+)", ln)
        if m and not m.group(1):
            n = n + 1 if prev_num or n else 1
            ln = f"{n}{m.group(3)}{m.group(4)}" + ln[m.end():]
            prev_num = True
        elif ln.strip() and not ln.startswith((" ", "\t")) and not re.match(r"^[-*•]\s", ln):
            n, prev_num = 0, False
        out.append(ln)
    return "\n".join(out)


# ---- "Here are 3 ideas:" over a list of 2 (the answer was cut): the intro never promises more than the list shows ----------------
_COUNT_WORD = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7}
_INTRO = re.compile(r"^(\W*(?:(?:sure|great|okay|ok|of course|certainly|absolutely|yes)[!.,]?\s+)?(?:here are|here're|these are|there are|i have)\s+(?:the\s+)?)(\d+|two|three|four|five|six|seven)"
                    r"(\s+(?:[\w-]+\s+){0,4}?(?:ideas|examples|projects|steps|parts|ways|options|applications|sensors)\b)", re.I)
_ITEM_LINE = re.compile(r"(?m)^\s*(?:(?:\d{1,2}[.)]|[-*\u2022])\s+\S|(?:\*\*)?[A-Z][\w /&'()-]{2,48}(?:\*\*)?\s*[:\u2013\u2014]\s+\S)")   # numbered, bulleted, or "Title: text"


def list_promise(text: str) -> tuple[int, int]:
    """(N promised by an intro like "Here are 3 ideas:", items actually shown), or (0, 0) when the answer promises no count."""
    first, _, rest = text.strip().partition("\n")
    m = _INTRO.match(first)
    if not m:
        return 0, 0
    n = int(m.group(2)) if m.group(2).isdigit() else _COUNT_WORD[m.group(2).lower()]
    return n, len(_ITEM_LINE.findall(rest))


def fix_count_intro(text: str) -> str:
    first, _, rest = text.partition("\n")
    m = _INTRO.match(first)
    if not m:
        return text
    n = int(m.group(2)) if m.group(2).isdigit() else _COUNT_WORD[m.group(2).lower()]
    items = len(_ITEM_LINE.findall(rest))
    if items < 1 or items >= n:
        return text
    return first[: m.start(2)] + str(items) + first[m.end(2):] + ("\n" + rest if rest else "")


# ---- a consistent, scannable layout for guides and step lists (3 Dec: "Test Move your hand" ran into the line, "Name - text" vs "Name: text") ----
_SECTION = re.compile(r"^\s*\*\*(Parts and wiring|Blocks|Test|Check|What to do):?\*\*:?\s*(.*)$", re.I)   # the colon may sit inside the bold: **Test:**
_STEP_LINE = re.compile(r"^(\s*\d{1,2}[.)]\s+)\*\*([^*\n]+?)\*\*\s*[\u2013\u2014-]\s+(.*)$")


def structure(text: str) -> str:
    """Section labels (**Parts and wiring**, **Blocks**, **Test**) on their own line with a blank line before; "1. **Name** - text" -> "1. **Name**: text"."""
    out: list[str] = []
    for ln in text.split("\n"):
        m = _SECTION.match(ln)
        if m:
            if out and out[-1].strip():
                out.append("")
            out.append(f"**{m.group(1).capitalize() if m.group(1).lower() != 'parts and wiring' else 'Parts and wiring'}**")
            if m.group(2).strip():
                out.append(m.group(2).strip())
            continue
        out.append(_STEP_LINE.sub(r"\1**\2**: \3", ln))
    return re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()


# ---- "I don't have more detail on the exact block names for that sensor yet." after a real answer to a question that named no part (3 Dec) ----
_NEEDLESS = re.compile(r"^\W*i (?:don'?t|do not) have (?:any |more |enough |that |the )?(?:detail|details|information|info)\b[^\n]*?(?:block names?|that sensor|this sensor|for it|exact|yet)[^\n]*$", re.I)


def drop_needless_disclaimer(text: str, named: bool) -> str:
    """The answer without a closing "I don't have more detail ..." sentence, when the student named no sensor / block and the answer says plenty before it.
    When the answer IS that sentence, or a part was named (an honest gap helps), nothing changes."""
    if named:
        return text
    paras = text.rstrip().split("\n\n")
    if len(paras) > 1 and _NEEDLESS.match(paras[-1].strip()) and len(re.findall(r"[A-Za-z]+", "\n\n".join(paras[:-1]))) >= 20:
        return "\n\n".join(paras[:-1]).rstrip()
    sents = re.split(r"(?<=[.!?])\s+", text.strip())
    if len(sents) > 2 and _NEEDLESS.match(sents[-1]) and len(re.findall(r"[A-Za-z]+", " ".join(sents[:-1]))) >= 20:
        return text.strip()[: text.strip().rfind(sents[-1])].rstrip()
    return text


# ---- "Also, I should correct my last reply: the block list I gave you was incomplete ..." (3 Dec: the model saw its own long list shortened and "corrected" it) ----
_SELF_CORRECT = re.compile(r"\b(?:i should correct|let me correct|to correct my (?:last|previous|earlier)|correcting my (?:last|previous|earlier)|my (?:last|previous|earlier) (?:reply|answer|list) (?:was|is) (?:incomplete|wrong|incorrect))\b", re.I)


def drop_self_correction(text: str) -> str:
    """The answer without a sentence / paragraph where the model "corrects" its previous reply nobody questioned, when real content remains."""
    paras = text.rstrip().split("\n\n")
    kept = [x for x in paras if not _SELF_CORRECT.search(x)]
    if kept and len(kept) < len(paras):
        return "\n\n".join(kept).rstrip()
    sents = re.split(r"(?<=[.!?])\s+", text.strip())
    kept_s = [x for x in sents if not _SELF_CORRECT.search(x)]
    if kept_s and len(kept_s) < len(sents) and len(re.findall(r"[A-Za-z]+", " ".join(kept_s))) >= 6:
        return " ".join(kept_s)
    return text
