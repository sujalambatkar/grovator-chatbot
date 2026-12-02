"""Student safety warnings, decided in code from config/safety.yaml (never by the model).

`safety_warnings(message, answer, sensor_ids, kind)` returns the warnings to show under an answer, most serious first.
Rules are data: add or edit entries in config/safety.yaml, no code change.
"""
import re
from functools import lru_cache
from pathlib import Path

import yaml

CONFIG = Path(__file__).resolve().parents[2] / "config" / "safety.yaml"
MAX_WARNINGS = 2
_ORDER = {"danger": 0, "caution": 1}


@lru_cache(maxsize=1)
def _rules(path: str = str(CONFIG)) -> list[dict]:
    rules = (yaml.safe_load(Path(path).read_text(encoding="utf-8")) or {}).get("rules", [])
    for r in rules:
        r["_msg"] = re.compile(r["message_words"], re.I) if r.get("message_words") else None
        r["_ans"] = re.compile(r["answer_words"], re.I) if r.get("answer_words") else None
        r["text"] = " ".join(str(r["text"]).split())
    return rules


# A definition or concept question ("what is alcohol?", "explain the flame sensor") is not a hands-on activity: no warning box.
_DEFINITION = re.compile(r"^\W*(?:what(?:'s| is| are| does)|whats|define|meaning of|tell me about|explain|describe|who|why (?:is|are|do|does)|how does [^?]{1,50} work)\b", re.I)
_ACTION = re.compile(r"\b(?:connect\w*|wir(?:e|ed|ing)|plug\w*|attach\w*|hook\w*|test\w*|power\w*|charg\w*|solder\w*|touch\w*|try|build|make|use|using|install\w*|switch\w*|turn\w*|run|measure\w*|put|add|set ?up|fix)\b", re.I)


def safety_warnings(message: str, answer: str, sensor_ids: list[str], kind: str | None = None, intent: str | None = None) -> list[dict]:
    """[{"id", "level", "title", "text"}], danger first, at most MAX_WARNINGS."""
    if not _ACTION.search(message) and (_DEFINITION.search(message) or intent == "general_tech"):
        return []
    out = []
    for r in _rules():
        if r.get("kinds") and kind not in r["kinds"]:
            continue
        hit = (bool(set(r.get("sensors", [])) & set(sensor_ids))
               or bool(r["_msg"] and r["_msg"].search(message))
               or bool(r["_ans"] and r["_ans"].search(answer)))
        if hit:
            out.append({"id": r["id"], "level": r["level"], "title": r["title"], "text": r["text"]})
    out.sort(key=lambda w: _ORDER.get(w["level"], 9))   # stable: file order inside a level
    return out[:MAX_WARNINGS]


# ---- Output side: the bot never tells a student to DO something dangerous, in any answer (canned, FAQ, model, build guide) ----
# A sentence is dropped when it instructs (verb) a hazard (object) and is not itself a warning ("never hold a lit match near it").
_HAZARD = (r"(?:lit (?:match|candle|lighter|cigarette|incense)\w*|(?:match(?:es)?|lighter|candle|cigarette|incense|matchstick|blowtorch|torch lighter)\b"
           r"|(?:open |naked )?(?:flame|fire)\b|butane|lighter gas|burning (?:paper|wood|material|object)\w*|smok(?:e|ing) (?:from )?(?:a )?(?:cigarette|fire))")
_DO = r"(?:hold|bring|put|place|move|wave|light|ignite|burn|expose|apply|strike|point|use|start|blow|touch|carry)\w*"
# an instruction: the verb opens the sentence / list step (after "**Test**"), or follows "by / then / you can / to ..." (not "given off by a flame")
_LEAD = r"(?:^\W*(?:\d+[.)]\s*)?(?:\*\*[^*]+\*\*:?\s*)?(?:(?:then|now|next|also|and|please|you (?:can|could|should|may|must))\s+)*|\b(?:by|then|and|to|can|should|could|will|try|you|please|now|next)\s+(?:\w+ing\s+)?)"
_UNSAFE = [re.compile(p, re.I) for p in (
    rf"{_LEAD}{_DO}\b[^.!?\n]{{0,60}}\b{_HAZARD}",
    rf"{_LEAD}(?:light|ignite|strike)\b[^.!?\n]{{0,40}}\b(?:match|candle|lighter|paper|fire)\w*",
    r"\b(?:heat|puncture|crush|short|overcharge|burn|cut open|open)\w*\b[^.!?\n]{0,25}\bbatter\w+",
    r"\b(?:touch|connect|plug|wire|attach|hook|bypass|splice)\w*\b[^.!?\n]{0,50}\b(?:mains|220 ?v|230 ?v|110 ?v|120 ?v|wall (?:socket|outlet)|live wires?)\b",
    r"\b(?:pour|spill|splash|dip|submerge|drop)\w*\b[^.!?\n]{0,40}\b(?:water|liquid|drink|coffee)\b[^.!?\n]{0,30}\b(?:on|onto|into|over)\b[^.!?\n]{0,25}\b(?:board|esp32|gateway|sensor|kit|circuit|battery)\b",
    r"\b(?:drink|swallow|sniff|inhale)\w*\b[^.!?\n]{0,30}\b(?:alcohol|gas|smoke|chemical)\w*",
)]
_WARNING = re.compile(r"\b(?:never|don'?t|do not|must not|should not|shouldn'?t|avoid|without|instead of|not safe|unsafe|dangerous|can'?t|cannot|no need to|please don'?t|stay away)\b", re.I)
SAFE_TEST_LINE = "Ask your teacher to help you test it in a safe way."


def is_unsafe_instruction(sentence: str) -> bool:
    return not _WARNING.search(sentence) and any(rx.search(sentence) for rx in _UNSAFE)


def strip_unsafe_instructions(text: str) -> str:
    """The answer without any sentence or list step that tells the student to do a dangerous thing. A dropped Test step becomes a safe one."""
    from app.guardrails.format import renumber
    out, changed = [], False
    for ln in text.split("\n"):
        parts = re.split(r"(?<=[.!?])\s+", ln)
        kept = [x for x in parts if not is_unsafe_instruction(x)]
        if len(kept) == len(parts):
            out.append(ln)
            continue
        changed = True
        left = " ".join(kept)
        body = re.sub(r"^\W*(?:\d+[.)])?\W*(?:\**(?:test|check)\**)?", "", left, flags=re.I)
        if re.search(r"[A-Za-z]{3}", body):
            out.append(left)
        elif re.match(r"^\W*(?:\d+[.)]\s*)?\W*(?:test|check)", ln, re.I):
            lead = re.match(r"^(\W*(?:\d+[.)]\s*)?)", ln).group(1)
            out.append(f"{lead}**Test** {SAFE_TEST_LINE}")
    res = re.sub(r"\n{3,}", "\n\n", "\n".join(out)).strip()
    return renumber(res) if changed else text
