"""Which sensors, blocks, kits and applications a text names."""
import difflib
import re
from app.chat.appkb.common import (
    norm, Entities, _LESSON_WORDS,
)


class DetectionMixin:
    # ------------------------------------------------------------------ detection
    def _add(self, alias: str, kind: str, ident: str) -> None:
        a = norm(alias)
        if len(a) >= 3:
            self._strong.append((re.compile(rf"(?<![a-z0-9]){re.escape(a)}s?(?![a-z0-9])"), kind, ident))
            if " " not in a and len(a) >= 6:
                self._single_words[a] = (kind, ident)

    def _build(self) -> None:
        for a in self.apps.values():
            for al in [a.title, *a.aliases]:
                self._add(al, "application", a.id)
            self._weak += [(re.compile(rf"(?<![a-z0-9]){re.escape(norm(w))}s?(?![a-z0-9])"), a.id) for w in a.weak_aliases]
        for s in self.k.sensors.values():
            for al in [s.name, *s.aliases]:
                self._add(al, "sensor", s.id)
        for b in self.k.blocks.values():
            if b.order:  # block sheet entries are found by _block_catalog_answer (titles repeat across sensors: "Get Temperature")
                continue
            for al in [b.title, *b.aliases]:
                self._add(al, "block", b.id)
        self._build_palette()
        for kit in self.k.kits.values():
            for al in [kit.name, *kit.aliases]:
                self._add(al, "kit", kit.id)
        self._strong.sort(key=lambda t: -len(t[0].pattern))

    def detect(self, text: str) -> Entities:
        t = norm(text)
        e, taken = Entities(), []
        for pat, kind, ident in self._strong:
            m = pat.search(t)
            if m and not any(s < m.end() and m.start() < en for s, en in taken):
                taken.append((m.start(), m.end()))
                getattr(e, kind + "s").append(ident)
        words = re.findall(r"[a-z0-9.]+", t)
        # a name split in two ("ultra sonice", "ultra sonik"): the joined pair must match a name that STARTS like its first word, so
        # "read pulseoximeter" (a block title) or "pulseoximeter data" never adds a sensor
        pairs = [(a + b, a) for a, b in zip(words, words[1:]) if len(a) >= 3 and len(b) >= 3 and not any(a.startswith(w) for w in self._single_words)]
        for tok, first in [*((x, None) for x in re.findall(r"[a-z0-9.]{6,}", t)), *pairs]:  # typos: "oxymeter", "pulseoximter"
            known = tok if tok in self._single_words else next((w for w in self._single_words if tok.startswith(w)), None)
            if known and first is None:
                continue   # a whole word: the patterns above already matched it
            if not known:
                close = difflib.get_close_matches(tok, list(self._single_words), n=1, cutoff=0.84)
                known = close[0] if close else None
            if known and (first is None or (len(known) >= 6 and known.startswith(first[:4]))):
                kind, ident = self._single_words[known]
                if ident not in getattr(e, kind + "s"):
                    getattr(e, kind + "s").append(ident)
        for pat, app_id in self._weak:
            if pat.search(t) and app_id not in e.weak:
                e.weak.append(app_id)
        return e

    def about_lesson(self, e: Entities) -> bool:
        """The message names the application, one of its blocks, its sensor, or a lesson word (LED, SpO2...)."""
        return bool(e.applications or e.blocks or e.weak or (set(e.sensors) & self._lesson_sensors()))

    def default_app(self) -> str | None:
        return next(iter(self.apps)) if len(self.apps) == 1 else None

    def app_label(self, e: Entities) -> str:
        a = (e.applications or e.weak or [self.default_app()])[0]
        return self.apps[a].title if a in self.apps else ""

    # ------------------------------------------------------------------ routing helpers
    def claims(self, message: str, e: Entities, recent: Entities | None = None) -> bool:
        """A message that names a generic gateway device ("LED") but is clearly about the lesson ("LED 2", "heart rate", "the program"),
        or follows a conversation about the lesson ("what about the LED?")."""
        return bool(e.weak and (_LESSON_WORDS.search(message) or (recent is not None and recent.strong)))

    def names_sheet_block(self, message: str) -> bool:
        """The message names a block of the palette ("what does the Repeat n times block do")."""
        m = norm(message)
        return any(len(t) >= 6 and t in m for t in (norm(b.title.split(" (")[0]) for b in self._sheet))

    def bare_word_sensor(self, message: str) -> str | None:
        """"alcohol", "the ultrasonic?": one distinctive word of exactly one sensor's name, and nothing else (30 Nov: "alcohol" went to the
        router, which merged it with the previous questions)."""
        t = re.sub(r"\b(?:the|a|an|and|so|ok|okay|please)\b", " ", norm(message)).strip()   # not "what about X": that is a follow-up
        if not t or " " in t or len(t) < 3:
            return None
        hits = {sid for sid, s in self.k.sensors.items() if s.kit_connections and norm(s.name).split()[:1] == [t]}
        return next(iter(hits)) if len(hits) == 1 else None

    def is_bare_name(self, message: str, e: Entities) -> bool:
        """"Alcohol sensor", "the ultrasonic sensor?": only a sensor name, no question about it."""
        if not e.sensors or len(message.split()) > 5:
            return False
        t = norm(message)
        for sid in e.sensors:
            s = self.k.sensors[sid]
            for a in sorted({s.name, *s.aliases, s.name.split(" (")[0], s.name.split()[0]}, key=len, reverse=True):
                t = re.sub(rf"(?<![a-z0-9]){re.escape(norm(a))}(?![a-z0-9])", " ", t)
        return not re.sub(r"\b(?:the|a|an|sensor|module|about|please|ok|okay|and|so)\b", " ", t).strip()
