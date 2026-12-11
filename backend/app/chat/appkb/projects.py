"""Capabilities, project ideas, build notes and the parts lists."""
from app.guardrails.format import renumber
import re
from app.chat.appkb.common import (
    AppAnswer, _CAPABILITY, _OUTPUT_VERB, _CAP_STOP, _CAP_SYN, _PROJECT_SYN,
)


class ProjectKnowledgeMixin:
    def capability(self, message: str) -> tuple[str, list[str]] | None:
        """"which sensors measure distance", "which one of these detects gas": (what is asked, the sensors whose own description says so).
        None when the message is not such a question. An empty list means no description matched (the model then picks from the parts list)."""
        m = _CAPABILITY.search(message)
        if not m:
            return None
        what = re.sub(r"\b(?:out of|from|of|in|among)\s+(?:these|them|those|the (?:kit|list|sensors?))\b|\b(?:in (?:the|my|our) kit)\b", " ", m.group("what"), flags=re.I)
        words = [w for w in re.findall(r"[a-z]+", what.lower()) if w not in _CAP_STOP]
        if not words:
            return None
        keys = [_CAP_SYN.get(w, w) for w in words]
        stems = [k[:6] if len(k) > 6 else k for k in keys]
        found = []
        outputs_only = bool(_OUTPUT_VERB.match(m.group("verb")))
        for sid, sn in self.k.sensors.items():
            if not sn.kit_connections or (outputs_only and sn.category != "Output"):
                continue
            text = f"{sn.name} {sn.working or ''} {sn.description or ''}".lower()
            if all(re.search(r"\b" + re.escape(st), text) for st in stems):
                found.append(sid)
        return " ".join(words), found

    def capability_answer(self, what: str, found: list[str]) -> AppAnswer:
        """The sensors whose description says they do it: name + the first sentence of what it is (0 tokens)."""
        def line(sid: str) -> str:
            sn = self.k.sensors[sid]
            return f"**{sn.name}**: " + re.split(r"(?<=[.!?])\s+", (sn.working or sn.description).strip())[0]
        text = line(found[0]) if len(found) == 1 else f"Sensors in the kit for {what}:\n\n" + "\n".join(f"- {line(x)}" for x in found[:8])
        return AppAnswer("catalog", text, [f"{self.k.sensors[x].name} > Sensor details" for x in found[:8]])

    def sensors_for_project(self, text: str, limit: int = 3) -> list[str]:
        """The sensors whose own description mentions what a project is for ("tremor detector" -> vibration -> the Vibration Sensor)."""
        best: dict[str, str] = {}   # one sensor per description word: the one whose NAME says it, else the first that mentions it
        for w in re.findall(r"[a-z]+", text.lower()):
            named_word = len(w) >= 5 and any(sn.kit_connections and sn.name.lower().startswith(w) for sn in self.k.sensors.values())   # "alcohol free zone": the Alcohol Sensor
            for key in _PROJECT_SYN.get(w, (w,) if (w in ("buzzer", "pump", "servo", "relay") or named_word) else ()):
                stem = key[:6] if len(key) > 6 else key
                cands = [sid for sid, sn in self.k.sensors.items() if sn.kit_connections
                         and re.search(r"\b" + re.escape(stem), f"{sn.name} {sn.working or ''} {sn.description or ''}".lower())]
                named = [sid for sid in cands if stem in self.k.sensors[sid].name.lower()]
                if cands and key not in best:
                    best[key] = (named or cands)[0]
        return list(dict.fromkeys(best.values()))[:limit]

    def ideas_parts(self, answer: str) -> AppAnswer | None:
        """"how do I create these projects?" after a list of ideas: each idea's parts and the blocks those parts use (0 tokens). The ideas are
        the numbered / bulleted lines of the previous answer that start with a title; the parts are the sensors each line names."""
        items = []
        for line in answer.split("\n"):
            m = re.match(r"^\s*(?:\d{1,2}[.)]|[-*\u2022])\s+\**([^:*\n]{3,70}?)\**\s*[:\u2013-]\**\s*(.+)$", line)
            if not m:
                continue
            ids = list(dict.fromkeys(x for x in self.detect(line).sensors if x in self.k.sensors and self.k.sensors[x].kit_connections))
            if ids:
                items.append((m.group(1).strip(" *"), ids))
        if len(items) < 2:
            return None
        known = {b.title for b in self._sheet}
        general = [t for t in ("Start", "Repeat while / until", "If ... do") if t in known]
        out, srcs = ["Here is what each project uses:"], []
        for i, (title, ids) in enumerate(items[:4], 1):
            blocks = [t for sid in ids for t in self._key_blocks(sid)]
            out.append(f"**{i}. {title}**\n- Parts: " + ", ".join(self.k.sensors[x].name for x in ids) + ", ESP32 kit"
                       + "\n- Blocks: " + ", ".join(dict.fromkeys([*general[:1], *blocks, *general[1:]])))
            srcs += [f"{self.k.sensors[x].name} > Sensor details" for x in ids]
        out.append("Tell me which one you want to build and I will go through it step by step.")
        return AppAnswer("blocks", "\n\n".join(out), list(dict.fromkeys(srcs)))

    _ORDINAL = {"first": 1, "1st": 1, "one": 1, "second": 2, "2nd": 2, "two": 2, "third": 3, "3rd": 3, "three": 3, "fourth": 4, "4th": 4, "four": 4}

    def idea_choice(self, answer: str, message: str) -> list[str]:
        """"let's build the second one" / "build the automatic classroom lights" after a list of ideas: the sensors of THAT idea."""
        blocks: list[tuple[str, str]] = []   # (title, text of the idea)
        for line in answer.split("\n"):
            m = re.match(r"^\s*(?:\*\*)?(?:\d{1,2}[.)]|[-*\u2022])\s+\**(?:\d{1,2}[.)]\s*)?([^:*\n]{3,70}?)\**\s*(?:[:\u2013-]|$)", line)
            if m and (re.match(r"^\s*(?:\*\*)?\d", line) or not blocks):
                blocks.append((m.group(1).strip(" *"), line))
            elif blocks:
                blocks[-1] = (blocks[-1][0], blocks[-1][1] + "\n" + line)
        if len(blocks) < 2:
            return []
        msg = message.lower()
        pick = None
        for word, n in self._ORDINAL.items():
            if re.search(rf"\b(?:the )?{word}\b(?: one| idea| project)?", msg) and n <= len(blocks) and (word not in ("one", "two", "three", "four") or re.search(rf"\b(?:number|no\.?|idea|project) {word}\b", msg)):
                pick = blocks[n - 1]
                break
        if re.search(r"\b(?:last|final) (?:one|idea|project)\b", msg):
            pick = blocks[-1]
        if pick is None:   # by its title: the idea that shares the most title words with the message
            words = set(re.findall(r"[a-z]{4,}", msg))
            scored = sorted(((len(words & set(re.findall(r"[a-z]{4,}", t.lower()))), i) for i, (t, _) in enumerate(blocks)), reverse=True)
            if scored and scored[0][0] >= 1 and (len(scored) < 2 or scored[0][0] > scored[1][0]):
                pick = blocks[scored[0][1]]
        if pick is None:
            return []
        return list(dict.fromkeys(x for x in self.detect(pick[1]).sensors if x in self.k.sensors and self.k.sensors[x].kit_connections))[:3]

    def keep_real_block_steps(self, text: str, about: str = "") -> str:
        """A build guide's numbered steps must each name a real block: a near miss is corrected to the sheet's title, a step whose bold
        name is not a block ("**set up**", "**repeat**") is dropped, and the steps are renumbered."""
        known = {b.title.lower(): b.title for b in self._sheet}
        out = []
        for line in text.split("\n"):
            m = re.match(r"^(\s*\d{1,2}[.)]\s+)\*\*([^*]+)\*\*(.*)$", line)
            if m and m.group(2).strip().rstrip(":").lower() not in known:
                raw_name = m.group(2).strip().rstrip(":")
                full = [t for k, t in known.items() if k.startswith(raw_name.lower())]   # a short form of a real title: write the full title
                if len(full) == 1:
                    line = f"{m.group(1)}**{full[0]}**{m.group(3)}"
                else:
                    fixed = self.fix_near_block_names(f"**{raw_name}** block", about)
                    name = re.match(r"\*\*([^*]+)\*\*", fixed)
                    if name and name.group(1).lower() in known:
                        line = f"{m.group(1)}**{name.group(1)}**{m.group(3)}"
                    else:
                        continue
            out.append(line)
        return renumber("\n".join(out))

    def _key_blocks(self, sid: str) -> list[str]:
        """A part's main blocks: its first setup block ("Set ... at Pin") and its first two read / action blocks."""
        bl = [b.title for b in self._sheet if b.sensor == sid and "(named)" not in b.title]
        setup = [t for t in bl if t.lower().startswith("set ")][:1]
        return setup + [t for t in bl if t not in setup and not t.lower().startswith("set ")][:2]

    GENERAL_BLOCKS = ("Start", "Repeat while / until", "If ... do", "Comparison (=)", "Pause for n second(s)", "Print text")

    def build_notes(self, sensor_ids: list[str]) -> str:
        """Notes for a step-by-step build guide. BLOCKS first (the budget trims notes from the end; 1 Dec it cut Start / Repeat / If off a relay
        project): each part's key blocks and the general program blocks. Then each part, short: what it is and its first connections.
        Every name is a field of the knowledge files or a title of the block sheet."""
        parts, blocks = [], []
        for sid in sensor_ids[:4]:   # the model may choose up to 4 parts (3 Dec); the lead-in names exactly these
            sn = self.k.sensors[sid]
            kc = next((c for c in sn.kit_connections if c.kit == "esp32_kit"), sn.kit_connections[0] if sn.kit_connections else None)
            conn = ""
            if kc:
                roles = "; ".join(f"{p.pin} -> {p.connects_to}" for p in kc.pins[:3])
                conn = f" Connects to the {self._kit_short(kc.kit)} ({kc.interface or sn.interface}): {roles}."
            what = " ".join(re.split(r"(?<=[.!?:])\s+", (sn.working or sn.description).strip())[0].split()[:14]).rstrip(".:,;")
            if what.count("(") > what.count(")"):   # never end inside a bracket
                what = what[:what.rfind("(")].rstrip(" ,;")
            parts.append(f"- {sn.name} ({self._cat(sn)}): {what}.{conn}")
            blocks += self._key_blocks(sid)
        known = {b.title for b in self._sheet}
        general = [t for t in self.GENERAL_BLOCKS if t in known]
        return "BLOCKS: " + "; ".join(dict.fromkeys([*general[:1], *blocks, *general[1:]])) + "\n\nPARTS:\n" + "\n".join(parts)

    def part_menu(self) -> str:
        """Every kit part as "id|name|type", one per line: what the model chooses a project's parts from (it answers with ids)."""
        if not hasattr(self, "_part_menu"):
            self._part_menu = "\n".join(f"{sid}|{sn.name.split(' (')[0]}|{(sn.category or '').lower() if (sn.category or '') not in ('', '-') else 'module'}"
                                        for sid, sn in self.k.sensors.items() if sn.kit_connections)
        return self._part_menu

    def part_names(self) -> str:
        """Every sensor / module of the kits, as one short comma list (variants merged): what a problem-statement answer may build with."""
        if not hasattr(self, "_part_names"):
            out: list[str] = []
            for s in self.k.sensors.values():
                if not s.kit_connections:
                    continue
                n = re.sub(r"\s*\([^)]*\)|\b(?:Sensor|Module|Analog|V?2\.0|V2)\b", " ", s.name)
                n = re.sub(r"\s+", " ", n).strip(" -")
                if n and n.lower() not in (x.lower() for x in out):
                    out.append(n)
            self._part_names = ", ".join(out)
        return self._part_names
