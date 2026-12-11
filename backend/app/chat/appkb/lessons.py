"""Generic mode and the installed-application (lesson) builders."""
import re
from app.chat.appkb.common import (
    NOT_DOCUMENTED, norm, Entities, AppAnswer, _BLOCKS, _CODE, _FACT_Q, _CODE_TOKEN, uncovered_words, _MEASURE, _BLOCK_Q,
)


class LessonsMixin:
    # ---- generic mode (no application installed) -------------------------------------------------------
    def _generic_answer(self, message: str, e: Entities) -> AppAnswer | None:
        msg = message
        sensors = [x for x in e.sensors]
        s = self.k.sensors[sensors[0]] if sensors else None
        if _MEASURE.search(msg):
            having = [self.k.sensors[x] for x in sensors if self.k.sensors[x].how_it_measures] or [x for x in self.k.sensors.values() if x.how_it_measures]
            if len(having) == 1:
                h = having[0]
                return AppAnswer("how_it_measures", f"How the block code of the {h.name.split(' (')[0]} measures:\n" + "\n".join(f"- {t}" for t in h.how_it_measures), [f"{h.name} > How the block code measures"])
        if s:
            fact = self._sensor_fact(None, e, msg)
            if fact:
                return fact
        if e.blocks:
            b = self.k.blocks[e.blocks[0]]
            if _CODE.search(msg):
                return self._block_code_answer([b])
            if _BLOCK_Q.search(msg):
                return self._block_detail(b)
        carried = self._carried_sensors(msg, e)
        s = self.k.sensors[carried[0]] if carried else None   # a stale sensor must not answer a block question about something else
        if _BLOCKS.search(msg) or _CODE.search(msg) or (s and s.blocks and re.search(r"\bblocks?\b", msg, re.I)):
            if s and s.blocks:
                bl = [self.k.blocks[b] for b in s.blocks]
                if _CODE.search(msg) and not _BLOCKS.search(msg):
                    return self._block_code_answer(bl)
                chain = " -> ".join(f"[{b.title}]" for b in bl)
                text = (f"For the {s.name.split(' (')[0]} the documented blocks are, stacked top to bottom: {chain}. "
                        "Ask me to show the code of any block or what it does.")
                return AppAnswer("blocks", text, [f"Block: {b.title}" for b in bl],
                                 blocks=[{"order": i, "title": b.title, "description": b.description} for i, b in enumerate(bl, 1)])
        return None

    def _block_code_answer(self, bl) -> AppAnswer:
        if not any(b.code for b in bl):
            sid = next((b.sensor for b in bl if b.sensor), None)
            bl = [b for b in self.k.blocks.values() if sid and b.sensor == sid and b.code] or bl
        bl = [b for b in bl if b.code]
        if not bl:
            return AppAnswer("not_documented", "**No code available.**\n\nThe block sheet lists which blocks exist, where they are and what they do, but it gives no code for them. "
                             + NOT_DOCUMENTED + "\n\nI can show you ‘where the block is’ or ‘what it does’ instead.", ["Block sheet"])
        code = [{"title": b.title, "language": b.language, "code": b.code.rstrip(), "note": " ".join(b.code_notes)} for b in bl]
        return AppAnswer("code", "Here is the code behind " + ("this block." if len(bl) == 1 else "these blocks, in the order you stack them."),
                         [f"Block: {b.title}" for b in bl], code=code)

    def _statement(self, a, msg: str) -> AppAnswer | None:
        """"What does led_1.on() do?": find the line-by-line part of the lesson program that contains that statement."""
        toks = [re.sub(r"\s+", "", t.lower()) for t in _CODE_TOKEN.findall(msg.replace("`", ""))]
        toks = [t for t in toks if len(t) >= 6]
        if not toks:
            return None
        hits = [(i, ex) for i, ex in enumerate(a.program.explanations, 1) for tok in toks
                if any(tok in re.sub(r"\s+", "", frag.lower()) for frag in ex.code.split(" / "))]
        if not hits:
            return None
        i, ex = hits[0]
        extra = f" (This statement appears in {len(hits)} places in the program; this is the first.)" if len(hits) > 1 else ""
        text = f"That is part of this section of the lesson program:\n{ex.code.replace(' / ', chr(10))}\n\nWhat it does: " + " ".join(ex.meaning) + extra
        return AppAnswer("statement", text, [f"applications/{a.id}/line-by-line-{i}"])

    def _uncovered(self, msg: str, allowed: set[str]) -> list[str]:
        return uncovered_words(msg, allowed, self._strong)

    def _sensor_fact(self, a, e: Entities, msg: str) -> AppAnswer | None:
        """Plain facts of the sensor file (I2C address, frequency, UART baud rate, variable names): read from it, not searched for."""
        sid = e.sensors[0] if e.sensors else (a.circuit.sensor if (a and (e.any or not e.kits)) else None)
        s = self.k.sensors.get(sid or "")
        if not s or not _FACT_Q.search(msg) or not (e.sensors or re.search(r"\b(?:sensor|oximeter|max30102|i2c|uart)\b", msg, re.I)):
            return None
        m, src = msg.lower(), [f"sensors/{s.id}"]
        if s.i2c and re.search(r"address", m):
            return AppAnswer("fact", f"The {s.name.split(' (')[0]} uses I2C address {s.i2c.address} (SCL {s.i2c.scl}, SDA {s.i2c.sda}).", src)
        if s.i2c and re.search(r"frequency", m) and s.i2c.freq:
            return AppAnswer("fact", f"The I2C frequency in the block code is {s.i2c.freq} Hz.", src)
        if s.uart and re.search(r"baud", m):
            return AppAnswer("fact", f"The {s.name} uses UART {s.uart.uart_id} at {s.uart.baudrate} baud (TX GPIO{s.uart.tx_gpio}, RX GPIO{s.uart.rx_gpio} in the code).", src)
        if re.search(r"variable", m):
            return AppAnswer("fact", f"The variable names for the {s.name.split(' (')[0]} are: " + ", ".join(s.variables) + ".", src)
        if re.search(r"interface|i2c|uart", m):
            return AppAnswer("fact", f"The {s.name.split(' (')[0]} uses {s.interface}." + (" Not UART/RX/TX: the lesson's circuit uses SDA and SCL." if s.interface == "I2C" else ""), src)
        return None

    def _led_pin(self, a, n: int) -> AppAnswer | None:
        led = next((l for l in a.circuit.leds if l.name == f"led_{n}"), None)
        if led is None:
            return None
        text = (f"In the lesson program LED {n} ({led.name}) is set up as an output on GPIO{led.gpio}. It means: {led.meaning}. Which terminal of the LED board "
                f"its wire uses is not readable in the lesson's diagram, so I don't have that detail yet: ask your teacher.")
        return AppAnswer("led_pin", text, [f"applications/{a.id}/circuit"], images=self._img(a.circuit.image))

    def _controller_gap(self, a) -> AppAnswer:
        text = ("I don't have that detail yet. The documents I have don't say how the pulse oximeter connects to the Grovator controller. "
                "Its GPIO numbers are different from the ESP32 kit in the lesson (for example GPIO22 is Relay 2 on the controller, but it is the I2C clock, SCL, on the ESP32 kit), "
                "so I can't copy the lesson's wiring across. Please ask your teacher.")
        return AppAnswer("not_documented", text, ["kits/govator_controller_pi"], grounded=True)

    def _block_stack(self, a) -> AppAnswer:
        bl = [self.k.blocks[b] for b in a.block_stack]
        chain = " -> ".join(f"[{b.title}]" for b in bl)
        text = (f"You need 3 blocks, stacked top to bottom: {chain}. 'Use' sets up the sensor, 'Read' loads the sensor functions, and 'Store' puts the heart rate and "
                f"SpO2 into two variables you can use. Ask me to show the code of any block. The lesson's own program also uses blocks for the LED board, "
                f"time, print and if/else; I don't have their block definitions yet.")
        return AppAnswer("blocks", text, [f"blocks/{b.id}" for b in bl],
                         blocks=[{"order": i, "title": b.title, "description": b.description} for i, b in enumerate(bl, 1)], images=self._img("deck_page_11"))

    def _block_named(self, e: Entities):
        return self.k.blocks[e.blocks[0]] if e.blocks else None

    def _block_detail(self, b) -> AppAnswer:
        text = f"{b.title}: {b.description}"
        return AppAnswer("block", text, [f"blocks/{b.id}"], blocks=[{"order": 1, "title": b.title, "description": b.description}])

    def _code(self, a, e: Entities, msg: str, recent: Entities | None = None) -> AppAnswer:
        asks_program = re.search(r"\b(?:lesson|program|full|whole|complete|micropython)\b", msg, re.I)
        wants_block = bool(e.blocks) or re.search(r"\bblocks?\b", msg, re.I) or bool(recent and recent.blocks and not asks_program)
        if wants_block:
            bl = [self.k.blocks[i] for i in (e.blocks or a.block_stack)]
            code = [{"title": b.title, "language": b.language, "code": b.code.rstrip(), "note": " ".join(b.code_notes)} for b in bl]
            text = "Here is the code behind " + ("this block." if len(bl) == 1 else "the 3 blocks, in the order you stack them.")
            return AppAnswer("code", text, [f"blocks/{b.id}" for b in bl], code=code)
        text = ("Here is the lesson's program (MicroPython). It reads the heart rate and SpO2 forever, prints them, and lights LED 1, 2 or 3 by heart rate. "
                "Ask me to explain it line by line.")
        return AppAnswer("code", text, [f"applications/{a.id}/program"],
                         code=[{"title": a.title + ": program", "language": "python", "code": a.program.code.rstrip(), "note": " ".join(a.program.code_notes)}])

    def _line_by_line(self, a) -> AppAnswer:
        parts = [f"{i}. {e.code}\n   " + " ".join(e.meaning) for i, e in enumerate(a.program.explanations, 1)]
        text = "Here is what the lesson's program does, part by part:\n\n" + "\n\n".join(parts)
        return AppAnswer("explain_code", text, [f"applications/{a.id}/line-by-line-{i}" for i in range(1, len(a.program.explanations) + 1)])

    def _steps(self, a) -> AppAnswer:
        text = "The lesson uses a 5 step process:\n" + "\n".join(f"{s.n}. {s.title}: {s.text}" for s in a.steps)
        return AppAnswer("steps", text, [f"applications/{a.id}/steps"], images=self._img("deck_page_6"))

    def _thresholds(self, a) -> AppAnswer:
        rows = [{"sensor_pin": t.name, "kit_pin": t.rule, "note": t.result, "verified": True} for t in a.thresholds]
        text = ("These are the limits used in the lesson's program. SpO2: 95 or more prints 'Normal oxygen level', below 95 prints 'Low oxygen level'. "
                "Heart rate: 90 BPM or more lights LED 1, 80 to 89 lights LED 2, below 80 lights LED 3 (the LEDs follow the heart rate, not the oxygen level). "
                "A reading of 0 means no finger or no valid reading. These are classroom limits, not medical advice.")
        return AppAnswer("thresholds", text, [f"applications/{a.id}/logic"], {"title": "Limits in the lesson program", "columns": ["Case", "Rule", "What happens"],
                         "rows": rows, "note": "Classroom limits, not medical advice"})

    def _extra(self, a) -> AppAnswer:
        text = "Resources:\n" + "\n".join(f"- {r}" for r in a.resources) + "\n\nThink about it:\n" + "\n".join(f"- {q}" for q in a.extension_questions)
        return AppAnswer("extension", text, [f"applications/{a.id}/extension"])

    def _what_is(self, a) -> AppAnswer:
        s = self.k.sensors[a.circuit.sensor]
        text = (f"A pulse oximeter measures your heart rate (BPM) and the oxygen level in your blood (SpO2) from your fingertip. {a.science[1]} {a.science[2]} "
                f"The sensor turns that change into an electrical signal for the kit to read. {a.science[0]}")
        return AppAnswer("what_is", text, [f"sensors/{s.id}", f"applications/{a.id}/docs/lesson.md#4"], images=self._img("deck_page_18"))

    def _faq(self, a, msg: str) -> AppAnswer | None:
        t = " " + norm(msg) + " "
        best, score = None, 0
        for i, f in enumerate(a.faq, 1):
            for trig in [norm(x) for x in f.triggers] + [norm(f.q)]:
                if trig and f" {trig} " in t and len(trig) > score:
                    best, score = (i, f), len(trig)
        if not best:
            return None
        i, f = best
        return AppAnswer("faq", f.a, [f"applications/{a.id}/faq-{i}"])

    def images_for(self, sources: list[str]) -> list[dict]:
        """One related image for retrieved sections (the circuit diagram for wiring, the block program for code, ...)."""
        for src in sources:
            for a in self.apps.values():
                if src == f"applications/{a.id}/circuit":
                    return self._img(a.circuit.image)
                if src.startswith(f"applications/{a.id}/program") or "/line-by-line" in src or src.startswith("blocks/"):
                    return self._img("deck_page_11")
                if src.endswith("/steps") or src.endswith("/overview"):
                    return self._img("deck_page_6")
            if src.startswith("sensors/") and src.endswith("/measure"):
                return self._img("deck_page_18")
        return []
