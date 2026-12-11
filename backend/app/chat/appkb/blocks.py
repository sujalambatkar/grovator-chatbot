"""The block sheet: where / which / what-does, and checking block names in answers."""
import difflib
import re
from app.chat.appkb.common import (
    PALETTE_FOOTER, norm, Entities, AppAnswer, _BLOCKS, _CODE, _QUALIFIED, _ALL_BLOCKS, _CODE_WORDS, _EDITOR_HOWTO, _BLOCK_REF, _BLOCK_ARROW, _NEED_Q, _BLOCK_Q,
)


class BlocksMixin:
    # ------------------------------------------------------------------ block palette (the block sheet)
    def _build_palette(self) -> None:
        self._sheet = sorted((b for b in self.k.blocks.values() if b.order), key=lambda b: b.order)
        self._cats: dict[str, list[str]] = {}        # category -> sub-categories in sheet order ("" = the category has blocks of its own)
        for b in self._sheet:
            if b.sub_category not in self._cats.setdefault(b.category, []):
                self._cats[b.category].append(b.sub_category)
        self._cat_alias = {"functions": "Functions", "function": "Functions", "logic": "Logic", "mobile": "Mobile", "loops": "Loops", "loop": "Loops",
                           "math": "Math", "text": "Text", "variables": "Variables", "variable": "Variables", "common actions": "Common Actions-ESP32",
                           "common action": "Common Actions-ESP32", "common": "Common Actions-ESP32"}
        self._cat_alias = {a: c for a, c in self._cat_alias.items() if c in self._cats}
        self._sub_names: dict[str, str] = {}          # normalised sub-category / sensor name -> sub-category
        for b in self._sheet:
            if b.sub_category:
                self._sub_names[norm(b.sub_category)] = b.sub_category
                self._sub_names[norm(re.sub(r"\s*(?:sensor|display|board|controller)$", "", b.sub_category, flags=re.I))] = b.sub_category
        self._sub_names.pop("pulse oximeter", None)  # handled through the sensor entity (three versions)
        self._sub_names.pop("motor", None)

    def _subs_for(self, e: Entities, msg: str) -> list[str]:
        """The block sub-categories a message is about: through a detected sensor, or by the sub-category's own name."""
        subs: list[str] = []
        for sid in e.sensors:
            for b in self._sheet:
                if b.sensor == sid and b.sub_category not in subs:
                    subs.append(b.sub_category)
        t = norm(msg)
        for name, sub in sorted(self._sub_names.items(), key=lambda kv: -len(kv[0])):
            m = re.search(rf"(?<![a-z0-9]){re.escape(name)}(?![a-z0-9])", t) if len(name) >= 3 else None
            if m and sub not in subs:
                short = name != norm(sub)  # "sound" for "Sound Sensor": not when a task verb comes first ("play a sound", "detect motion")
                if short and re.search(r"\b(?:play|make|detect|measure|read|sense|check|find|monitor|control|show|display|turn|rotate|move|catch|know)\b", t[:m.start()]):
                    continue
                subs.append(sub)
        return subs

    @staticmethod
    def _place(b) -> str:
        return f"{b.category} > {b.sub_category}" if b.sub_category else b.category

    def _group(self, cat: str, sub: str):
        return [b for b in self._sheet if b.category == cat and b.sub_category == sub]

    @staticmethod
    def _md_list(bl) -> str:
        """Numbered list for the chat: bold block name, then what it does."""
        return "\n".join(f"{i}. **{b.title}**: {b.description}" for i, b in enumerate(bl, 1))

    def find_blocks(self, msg: str, e: Entities) -> list:
        """Blocks of the sheet named in the message: the title as a phrase, or all its meaningful words."""
        t = " " + norm(msg) + " "
        stop = {"on", "off", "a", "an", "the", "at", "as", "of", "to", "in", "for", "with", "from", "and", "or", "pin", "value", "set", "sensor", "block", "blocks"}
        hits, partial = [], []
        for b in self._sheet:
            nt = norm(re.sub(r"\(.*?\)", " ", b.title))
            if len(nt) < 3:
                continue
            if f" {nt} " in t or any(f" {norm(al)} " in t for al in b.aliases):
                hits.append((2, len(nt), b))
                continue
            words = [w for w in nt.split() if w not in stop]
            if len(words) >= 2 and all(f" {w} " in t for w in words):
                hits.append((1, len(nt), b))
            elif len(words) >= 3:  # most of the title's words ("calculate co value" for "Calculate CO value in ppm"): only used when nothing matches fully and one block stands out
                got = sum(f" {w} " in t for w in words)
                if got >= 2 and got / len(words) >= 0.6:
                    partial.append((got / len(words), got, b))
        if not hits and partial:
            partial.sort(key=lambda x: (-x[0], -x[1]))
            if len(partial) == 1 or partial[0][0] > partial[1][0]:
                return [partial[0][2]]
        if not hits:
            return []
        best = max(h[0] for h in hits)
        hits = [h for h in hits if h[0] == best]
        longest = max(h[1] for h in hits)
        out = [h[2] for h in hits if h[1] >= longest - 12]  # a longer title ("Get Climate Sensor Value from Pin") beats the short one it contains
        if len(out) > 1:  # the full title including its parentheses, "Set Buzzer (named) as Output at Pin", beats its plain sibling
            exact = [b for b in out if f" {norm(b.title)} " in t]
            out = exact or out
        subs = self._subs_for(e, msg)
        narrowed = [b for b in out if b.sub_category in subs]
        return narrowed or out

    def _block_catalog_answer(self, msg: str, e: Entities) -> AppAnswer | None:
        """Where a block is, which blocks a category / sensor has, and what a block does, from the block sheet (0 tokens)."""
        if not self._sheet or not re.search(r"\bblocks?\b|\bblock codes?\b|\btoolbox\b|\bpalette\b", msg, re.I) or _CODE.search(msg) and self.k.blocks and e.blocks:
            return None
        src = ["Block sheet"]
        total = len(self._sheet)
        # 0) a request for the code behind a block: the sheet has none, so the answer is fixed ("block code" alone means "blocks", not Python)
        if _CODE_WORDS.search(msg) and not e.blocks:
            bl = self.find_blocks(msg, e)
            if not bl:
                own = self.detect(msg)
                bl = [b for sub in self._subs_for(own, msg) for b in self._group(self._sheet_cat(sub), sub)]
            if bl:
                return self._block_code_answer(bl)
        # 1a) ALL the blocks: the whole sheet in palette order, whatever the last topic was (3 Dec: "list all the blocks" got one ESP Camera block)
        if _ALL_BLOCKS.search(msg) and not self.detect(msg).sensors and not self._cat_named(msg):
            parts = []
            for c, subs in self._cats.items():
                if subs == [""]:
                    bl = self._group(c, "")
                    parts.append(f"**{c}** ({len(bl)} blocks)\n\n" + "; ".join(b.title for b in bl))
                else:
                    n = sum(len(self._group(c, x)) for x in subs)
                    parts.append(f"**{c}** ({n} blocks)\n\n" + "\n".join(f"- **{x}**: " + "; ".join(b.title for b in self._group(c, x)) for x in subs))
            return AppAnswer("blocks", f"Here are all {total} blocks of the block editor, grouped as in the palette:\n\n" + "\n\n".join(parts)
                             + "\n\nAsk me about any block to see where it is and what it does.", src)
        # 1) what exists at all
        if re.search(r"\bhow many\b[^?.!]{0,30}\bblocks?\b|\b(?:categories|groups|sections|drawers)\b[^?.!]{0,30}\bblocks?\b|\bblocks?\b[^?.!]{0,30}\b(?:categories|groups|sections|drawers)\b|\bwhat (?:kinds?|types?) of blocks\b", msg, re.I) and not self._subs_for(e, msg):
            lines = []
            for c, subs in self._cats.items():
                if subs == [""]:
                    lines.append(f"- **{c}**: {len(self._group(c, ''))} blocks")
                else:
                    lines.append(f"- **{c}**: {sum(len(self._group(c, x)) for x in subs)} blocks, in {len(subs)} groups (one per sensor or device)")
            return AppAnswer("blocks", f"**The block editor has {total} blocks** in these categories:\n\n" + "\n".join(lines)
                             + "\n\nAsk me about a category (for example ‘Math’) or a sensor (for example ‘the buzzer’) and I will list its blocks.", src)
        # 2) where is a block / what does a block do
        named = self.find_blocks(msg, e)
        where_q = re.search(r"\bwhere\b|\bwhich (?:category|group|section|drawer|menu|sub-?category)\b|\bwhat (?:category|group|section|drawer)\b|\b(?:find|found|locate|located|situated|under|belongs?)\b", msg, re.I)
        what_q = _BLOCK_Q.search(msg) or where_q or _NEED_Q.search(msg)
        if named and what_q:
            subs = {b.sub_category for b in named}
            if len(named) > 1 and len(subs) == 1:
                return AppAnswer("blocks", f"**{len(named)} blocks match.** They are all in **{self._place(named[0])}**:\n\n" + self._md_list(named), src, footer=PALETTE_FOOTER)
            if len(named) > 1 and len(subs) > 1:
                places = "\n".join(f"- {self._place(b)}" for b in named)
                text = f"**{named[0].title}** exists in {len(named)} places:\n\n{places}\n\nTell me which sensor you mean and I will show you that block."
                return AppAnswer("block", text, src)
            b = named[0]
            grp = self._group(b.category, b.sub_category)
            idx = grp.index(b) + 1
            where_line = f"**{b.title}** is in **{self._place(b)}** (block {idx} of {len(grp)} in that group)."
            asks_what = bool(re.search(r"\bwhat\b|\bexplain\b|\bdescribe\b|\bpurpose\b|\bused for\b|\bhow (?:does|do|is|to)\b|\bmeaning\b", msg, re.I))
            asks_group = bool(re.search(r"\bgroup\b|\border\b|\bnext\b|\bafter\b|\bbefore\b|\bwith it\b|\balongside\b|\bsiblings?\b", msg, re.I))
            if where_q and not asks_what:
                text = where_line
            elif asks_what and not where_q:
                text = f"**{b.title}**: {b.description}"
            else:
                text = f"{where_line}\n\n**What it does:** {b.description}"
            if asks_group and b.sub_category and len(grp) > 1:
                text += "\n\n**The group, in order:**\n\n" + "\n".join(f"{i}. " + (f"**{x.title}** (this one)" if x is b else x.title) for i, x in enumerate(grp, 1))
            return AppAnswer("block", text, [f"Block: {b.title}"])
        # 3) the blocks of one sensor / sub-category
        # a sensor carried over from the previous turn only counts for a real follow-up ("which blocks does it need?"), never for a message that asks about a block we could not find
        own = self.detect(msg)
        follow_up = bool(re.search(r"\b(?:it|its|that|this|them|those|these|same)\b", msg, re.I)) and not (where_q and re.search(r"\bblock\b", msg, re.I))
        subs = self._subs_for(own if own.sensors else (e if follow_up else own), msg)
        if subs and not self._cat_named(msg):
            bl = [b for sub in subs for b in self._group(self._sheet_cat(sub), sub)]
            names = " and ".join(subs)
            text = (f"**{names}**: {len(bl)} block{'s' if len(bl) != 1 else ''} (in the block editor under {self._sheet_cat(subs[0])} \u203a {subs[0]}).\n\n"
                    "In this order, from the top:\n\n" + self._md_list(bl))
            return AppAnswer("blocks", text, sources=[f"Blocks: {self._sheet_cat(subs[0])} > {n}" for n in subs])
        # 4) a whole category
        cat = self._cat_named(msg)
        if cat:
            bl = [b for b in self._sheet if b.category == cat]
            return AppAnswer("blocks", f"**{cat}**: {len(bl)} blocks, in the order they appear in the editor:\n\n" + self._md_list(bl), [f"Block category: {cat}"], footer=PALETTE_FOOTER)
        if _BLOCKS.search(msg) and not e.sensors and not named and not [w for w in norm(msg).split() if w not in self._TASK_STOP]:  # "Which blocks do I need?": which task or sensor?
            cats = "\n".join(f"- {c.replace('-ESP32', '')}" for c in self._cats if c != "Sensors-ESP32")
            return AppAnswer("blocks", f"**I know {total} blocks.** Which ones do you need?\n\n**Tell me a sensor**, for example ‘the buzzer’ or ‘the ultrasonic sensor’, or **a category**:\n\n{cats}\n- Sensors (one group per sensor)", src)
        # 5) which sensors have blocks
        if re.search(r"\bsensors?\b", msg, re.I) and re.search(r"\b(?:which|what|list|show|all)\b", msg, re.I) and not e.sensors:
            subs = [x for x in self._cats.get("Sensors-ESP32", []) if x]
            return AppAnswer("blocks", f"**{len(subs)} sensors and devices have blocks** (category Sensors-ESP32):\n\n" + ", ".join(subs) + "\n\nAsk me for the blocks of any one, for example ‘Which blocks do I need for the flame sensor?’", src)
        return None

    _TASK_STOP = frozenset("a an the to of for in on at is are do does i we you my me need needed use used using which what block blocks code want how can should would will "
                           "make get with and or it this that sensor sensors thing something program build create by from be as into when".split())

    def _carried_sensors(self, msg: str, e: Entities) -> list[str]:
        """Sensors the message is about: the ones it names; those carried over from the conversation only for a real follow-up ("it", "that sensor")."""
        own = self.detect(msg).sensors
        if own:
            return own
        return list(e.sensors) if re.search(r"\b(?:it|its|that|this|them|those|these|same)\b", msg, re.I) else []

    _FOLLOW_BLOCKS = re.compile(r"\b(?:explain|describe|tell me (?:more )?about|what (?:do|does)|how (?:do|does)|show)\b[^?.!]{0,30}\b(?:those|these|them|the above|that)\b[^?.!]{0,15}\bblocks?\b"
                                r"|\b(?:explain|describe)\s+(?:those|these|them)\b", re.I)

    def follow_up(self, message: str, previous_user: str) -> AppAnswer | None:
        """"Explain those blocks": the blocks of the previous palette answer again, each with what it does (0 tokens)."""
        if not self._sheet or not previous_user or not self._FOLLOW_BLOCKS.search(message):
            return None
        r = self.answer(previous_user, self.detect(previous_user), Entities())
        return r if r and r.kind in ("blocks", "block") else None

    # ---- wiring hazards: tell the student to stop / not to do it, then show the correct wiring ----------------------------
    def _qualified(self, message: str) -> bool:
        """A negated / qualified message. A qualifier word that is part of a block's own title ("the Not block") does not count."""
        text = message
        for b in self._sheet:
            if _QUALIFIED.search(b.title):
                plain = re.sub(r"\(.*?\)", "", b.title).strip()
                text = re.sub(r"(?i)\b" + re.escape(plain) + r"\b(?=\s+blocks?\b)|(?<=the )" + re.escape(plain) + r"\b", " ", text)
        return bool(_QUALIFIED.search(text))

    def _sheet_cat(self, sub: str) -> str:
        return next((b.category for b in self._sheet if b.sub_category == sub), "")

    def _cat_named(self, msg: str) -> str | None:
        t = norm(msg)
        for alias, cat in sorted(self._cat_alias.items(), key=lambda kv: -len(kv[0])):
            if re.search(rf"(?<![a-z0-9]){alias}(?![a-z0-9])[^?.!]{{0,12}}(?:category|blocks?|drawer|group|section)|(?:category|drawer|group|section)\s+{alias}\b|\b{alias}\s+blocks?\b", t):
                return cat
        return None

    def editor_howto(self, message: str, e: Entities) -> AppAnswer | None:
        """How to write / run / save a program: what the platform notes say, and an honest "not documented" for the steps."""
        if not _EDITOR_HOWTO.search(message) or e.sensors or e.blocks:
            return None
        text = ("### Writing a program in the block editor\n\n"
                "- The block editor is built into your course: after a lesson's slides and videos, a practice window opens where you build the program with blocks.\n"
                "- Your programs run in the cloud.\n"
                "- The base blocks (functions, logic, loops, math, text, variables) are the same for both kits; the sensor blocks change with your kit.\n\n"
                "I don't have the exact steps for running, saving or sharing a program yet, so I won't guess. Follow your lesson's instructions or ask your teacher.\n\n"
                "I can tell you which blocks a sensor needs, where a block is in the palette, or how to connect a sensor.")
        return AppAnswer("editor_howto", text, ["Grovator platform notes"], grounded=True)

    def fix_near_block_names(self, text: str, about: str = "") -> str:
        """A block name the model got almost right is replaced by the real block-sheet title (close match only): by spelling, or by
        words when the name has the same verb and most of its words in one block of a sensor this chat is about."""
        titles = list(dict.fromkeys(b.title for b in self._sheet))
        low = {t.lower(): t for t in titles}
        verb = lambda s: {"read": "get"}.get(s.split()[0].lower(), s.split()[0].lower()) if s.split() else ""   # noqa: E731
        for name in self.unknown_block_names(text):
            same = [t for t in low if verb(t) == verb(name)]   # "Set X" never becomes "Get X": that is another block
            m = difflib.get_close_matches(name.lower(), same, n=1, cutoff=0.8)
            if m:
                text = text.replace(name, low[m[0]])
                continue
            nw = set(norm(name).split()) - {"the", "a", "an", "of", "from", "to", "at", "block", "pin", "value", "sensor"}
            named = set(self.detect(f"{about} {text}").sensors)   # blocks of the sensors this chat names, not of a look-alike sensor
            pool = list(dict.fromkeys(b.title for b in self._sheet if b.sensor in named and verb(b.title) == verb(name)))
            scored = sorted(((len(nw & set(norm(t).split())), t) for t in pool), reverse=True)
            if nw and scored and scored[0][0] / len(nw) >= 0.6 and (len(scored) == 1 or scored[1][0] < scored[0][0]):
                text = text.replace(name, scored[0][1])
        return text

    def unknown_block_names(self, text: str) -> list[str]:
        """Block names in an answer that are not in the block sheet (nor a palette category / sensor group)."""
        if not self._sheet:
            return []
        titles = [norm(b.title) for b in self._sheet]
        with_blocks = {b.sensor for b in self._sheet if b.sensor}   # "the DHT11 block" = that sensor's blocks; a pump has none, so "Water Pump block" stays unknown
        sensor_names = {norm(x) for sid, sn in self.k.sensors.items() if sid in with_blocks for x in (sn.name, sn.name.split(" (")[0], *sn.aliases)}
        known = set(titles) | sensor_names | {norm(c) for c in self._cats} | {norm(x) for subs in self._cats.values() for x in subs if x} | set(self._sub_names) | set(self._cat_alias)
        bad: list[str] = []
        for m in [*_BLOCK_REF.finditer(text), *_BLOCK_ARROW.finditer(text)]:
            name = next((g for g in m.groups() if g), "").strip(" .:")
            n = re.sub(r"\s*\b(?:block|blocks)$", "", norm(name)).strip()
            if not n or n in known:
                continue
            # "Calculate Distance" for "Calculate Distance (Logic)" is real; "Number -> Text" is not real just because "Number" is a block
            if any(n in t for t in titles if len(n) >= 4) or any(t in n and len(t) >= 0.7 * len(n) for t in titles if len(t) >= 6):
                continue
            if name not in bad:
                bad.append(name)
        return bad

    def block_titles_for(self, text: str, limit: int = 30) -> list[str]:
        """Real block titles for the sensors / sensor groups a text is about (for a strict retry)."""
        e = self.detect(text)
        subs = self._subs_for(e, text)
        out = [b.title for b in self._sheet if b.sub_category in subs]
        return list(dict.fromkeys(out))[:limit]
