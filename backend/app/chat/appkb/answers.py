"""The template answer entry point and its wiring / build builders."""
import re
from app.chat.appkb.common import (
    NOT_DOCUMENTED, _MEDIA_URL, Entities, AppAnswer, _WIRING, _LINE_BY_LINE, _BLOCKS, _CODE, _STEPS, _THRESH, _EXTRA, _WHAT_DOES, _BUILD, _PLAIN_LEAD, _LOOKUP, _COUNT_Q, _ALL_BLOCKS, _MEASURE, _GENERIC_REF, _SPEC_Q, _LED_Q, _DEF_CUE, _YN_START, _BLOCK_Q,
)


class AnswersMixin:
    # ------------------------------------------------------------------ answers
    def answer(self, message: str, e: Entities, recent: Entities, hw_named: bool = False, page_only: bool = False) -> AppAnswer | None:
        """A deterministic answer, or None to fall through to retrieval / the model. A yes/no question gets its verdict FIRST ("**Yes.** ...")."""
        if not self.apps:   # the generic knowledge base: templates only for plain questions
            if self._qualified(message):
                return None   # "I only asked about X", "is it important to...", "why...", "without...": the model reads it
            if _YN_START.search(message):
                lead = self._yes_no_lead(message, e)   # a verdict only when the FILES decide it (need-a-block, is-there-a-block, interface, connect to this kit)
                if not lead:
                    return None   # "can I use X for Y?", "do I have to...": the model, never a "Yes" because X is documented
                sid = (self.detect(message).sensors or [None])[0]
                return AppAnswer("yes_no", lead, [f"{self.k.sensors[sid].name} > Sensor details"] if sid else ["Block sheet"])
            if not _PLAIN_LEAD.search(message) and not _ALL_BLOCKS.search(message) and not _COUNT_Q.search(message) and not re.search(r"\b(?:vcc|gnd|data|signal|trig|echo|sda|scl|tx|rx)\s+(?:pin|wire)\b", message, re.I) and not (self._sheet and _LOOKUP.search(message) and self.find_blocks(message, e)):
                return None   # a statement, not a how / what / which / show question (a block name plus "locate / find / where" is a lookup)
        r = self._answer_inner(message, e, recent, hw_named, page_only)
        if self.apps and (r is None or r.kind != "not_documented") and _YN_START.search(message) and not (r is not None and r.kind in ("safety_stop", "yes_no")):
            lead = self._yes_no_lead(message, e)
            if lead:   # a yes/no question gets the verdict and at most one supporting line: not the whole detail answer
                sid = (self.detect(message).sensors or [None])[0]
                src = r.sources if r is not None else ([f"{self.k.sensors[sid].name} > Sensor details"] if sid else ["Block sheet"])
                return AppAnswer("yes_no", lead, src)
        if r is not None and r.kind == "blocks" and _WIRING.search(message):   # "how do I connect X and which blocks do I need?": both parts were asked
            own = [self.k.sensors[x] for x in self.detect(message).sensors if x in self.k.sensors and self.k.sensors[x].kit_connections]
            if own:
                conn = self._guide_connect(own[0], self.detect(message).kits)[0]
                r.text = f"### How to connect the {own[0].name.split(' (')[0]}\n\n{conn}\n\n### Blocks\n\n{r.text}"
        return r

    def _answer_inner(self, message: str, e: Entities, recent: Entities, hw_named: bool = False, page_only: bool = False) -> AppAnswer | None:
        """The deterministic answer builders (see answer())."""
        if _SPEC_Q.search(message) and (e.sensors or e.kits or re.search(r"\b(?:sensor|kit|controller|module|board)\b", message, re.I)):
            return AppAnswer("not_documented", NOT_DOCUMENTED + " (The sensor and kit documents do not give weight, size or price.)", ["Sensor list"])
        palette = self._block_catalog_answer(message, e)
        if palette:
            return palette
        if not (hw_named and not page_only and not e.strong):  # a gateway device NAMED in the message (not just an open page) keeps the old flow
            cat = self._catalog_answer(message, e)
            if cat:
                return cat
        if not self.apps:  # generic knowledge base: sensors, kits and blocks only (applications can be added later as files)
            return self._generic_answer(message, e)
        if (e.sensors and all(self.k.sensors[x].kit_connections and x not in self._lesson_sensors() for x in e.sensors)
                and not e.applications and not e.blocks):
            return None  # about another sensor of the list (e.g. "what if the ultrasonic sensor is not working"): not the lesson, so retrieval answers
        ctx = e.merge(recent) if (e.strong or recent.strong) else e
        app_id = (ctx.applications or ctx.weak or [None])[0]
        if app_id is None and ctx.sensors:
            app_id = next((a.id for a in self.apps.values() if a.circuit.sensor in ctx.sensors), None)
        if app_id is None and not hw_named and self.default_app() and not (e.kits and not e.sensors):
            app_id = self.default_app()  # one application installed: "How do I connect the sensor?" is about it
        if app_id is None:
            return None
        a = self.apps[app_id]
        msg = message
        from_default = not (e.applications or e.sensors or e.blocks or e.kits or e.weak or recent.strong)  # nothing in the message points at the lesson
        if hw_named and not (e.applications or e.sensors or e.blocks):
            # a generic gateway word ("led") plus an application hint ("spo2", "LED 3 OFF"): only the exact FAQ / limits are safe to answer
            return (self._faq(a, msg) if e.weak else None) or (self._thresholds(a) if (e.weak and _THRESH.search(msg)) else None)

        if "govator_controller_pi" in e.kits and re.search(r"\bled\b|led board", msg, re.I) and _WIRING.search(msg):
            return self._controller_gap(a)  # the lesson's LED board on the controller is not documented

        if _LINE_BY_LINE.search(msg):
            return self._line_by_line(a)
        if _BUILD.search(msg) and not _CODE.search(msg):
            return self._build_guide(a)
        if _MEASURE.search(msg):
            how = self.k.sensors[a.circuit.sensor].how_it_measures
            if how:
                return AppAnswer("how_it_measures", "How the block code measures:\n" + "\n".join(f"- {h}" for h in how), [f"sensors/{a.circuit.sensor}/measure"])
        stmt = self._statement(a, msg)
        if stmt:
            return stmt
        fact = self._sensor_fact(a, e, msg)
        if fact:
            return fact
        block = self._block_named(e)
        if block and _BLOCK_Q.search(msg) and not _CODE.search(msg):
            return self._block_detail(block)
        if _CODE.search(msg) and not _BLOCKS.search(msg):
            return self._code(a, e, msg, recent)
        if _BLOCKS.search(msg):
            return self._block_stack(a)
        led = _LED_Q.search(msg)
        if led and (_WIRING.search(msg) or re.search(r"\b(?:gpio|pin|port)\b", msg, re.I)):
            return self._led_pin(a, int(led.group(1)))
        if _WIRING.search(msg) and not _STEPS.search(msg) and (not from_default or _GENERIC_REF.search(msg)):
            return self._wiring(a, e)  # ("how do I connect the MPU6050" must not be answered with the lesson's wiring)
        if _STEPS.search(msg):
            return self._steps(a)
        if _EXTRA.search(msg):
            return self._extra(a)
        faq = self._faq(a, msg)
        if faq:
            return faq
        if _THRESH.search(msg) and (ctx.any or e.any):
            return self._thresholds(a)
        if _WHAT_DOES.search(msg) and _DEF_CUE.search(msg):
            return self._what_is(a)
        return None

    # ---- builders -------------------------------------------------------------------------------
    def _img(self, media_id: str) -> list[dict]:
        m = self.k.media.get(media_id)
        return [{"url": _MEDIA_URL + m.file, "caption": m.caption, "verified": m.verified}] if m else []

    def _wiring(self, a, e: Entities) -> AppAnswer:
        base = f"applications/{a.id}"
        if "pulseoximeter_v2_uart" in e.sensors and "pulseoximeter_max30102" not in e.sensors:
            s = self.k.sensors["pulseoximeter_v2_uart"]
            rows = [{"sensor_pin": p.pin, "kit_pin": p.connects_to, "note": "", "verified": False} for p in s.pins]
            text = ("The V2.0 pulse oximeter is a different version from the one in the lesson: it talks over UART, not I2C. "
                    "The document gives these connections: 3V3 to 3.3V, GND to GND, RX to TXD, TX to RXD (TX and RX are crossed). "
                    "Which terminals on the kit carry TXD and RXD is not documented yet, and the table is not confirmed, so please check with your teacher.")
            return AppAnswer("wiring", text, [f"sensors/{s.id}"], {"title": f"{s.name}: connections", "columns": ["Sensor pin", "Connects to", "Note"],
                             "rows": rows, "note": "Not confirmed: see GAPS.md"}, grounded=True)
        sensor = self.k.sensors[a.circuit.sensor]
        kit = self.k.kits[a.circuit.kit]
        rows = [{"sensor_pin": c.sensor_pin, "kit_pin": c.kit_pin, "note": c.note, "verified": c.verified} for c in a.circuit.connections]
        pins = ", ".join(f"{c.sensor_pin} to {c.kit_pin}" for c in a.circuit.connections)
        leds = ", ".join(f"{l.name} = GPIO{l.gpio}" for l in a.circuit.leds)
        text = (f"The {sensor.name.split(' (')[0]} connects to the {kit.name.split(' (')[0]} with 4 wires (it uses {sensor.interface}): {pins}. "
                f"The program sets the LEDs on {leds}. Which terminals of the LED board each wire uses is not readable in the lesson's "
                f"diagram, so I don't have that detail yet: ask your teacher. "
                f"This is the wiring for the ESP32 kit in the lesson. If you are using the Grovator controller instead, tell me: that connection is not documented yet.")
        return AppAnswer("wiring", text, [f"{base}/circuit"], {"title": "Pulse oximeter to ESP32 kit", "columns": ["Sensor pin", "Kit pin", "Note"],
                         "rows": rows, "note": "From the lesson's circuit diagram"}, images=self._img(a.circuit.image))

    def _build_guide(self, a) -> AppAnswer:
        """Required parts + connections + numbered instructions, assembled from the application file."""
        k = self.k
        parts = [(k.sensors.get(c) or k.kits.get(c)).name if not c.startswith("other:") else c[6:] for c in a.components]
        steps = a.build_steps or [f"{s.title}: {s.text}" for s in a.steps]
        text = ("To create this application you need:\n" + "\n".join(f"- {p}" for p in parts)
                + "\n\nConnections (ESP32 kit): see the table below.\n\nStep by step:\n" + "\n".join(f"{i}. {t}" for i, t in enumerate(steps, 1)))
        rows = [{"sensor_pin": c.sensor_pin, "kit_pin": c.kit_pin, "note": c.note, "verified": c.verified} for c in a.circuit.connections]
        bl = [k.blocks[b] for b in a.block_stack]
        return AppAnswer("build_guide", text, [f"applications/{a.id}/steps", f"applications/{a.id}/circuit", *[f"blocks/{b.id}" for b in bl]],
                         {"title": "Pulse oximeter to ESP32 kit", "columns": ["Sensor pin", "Kit pin", "Note"], "rows": rows, "note": "From the lesson's circuit diagram"},
                         blocks=[{"order": i, "title": b.title, "description": b.description} for i, b in enumerate(bl, 1)],
                         images=self._img(a.circuit.image))
