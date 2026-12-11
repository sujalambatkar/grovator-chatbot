"""Sensor records and the sensor catalog templates: about, connect, voltage, pins, counts."""
import re
from app.chat.appkb.common import (
    NOT_DOCUMENTED, Entities, AppAnswer, _WIRING, _CODE, _STEPS, _BUILD, _VOLT_Q, _SHIFT_RULE, _SHIFT_PLAIN, _TROUBLE, _HOW_WORKS, _ABOUT, _ABOUT_WORDS, _CONNECT_WORDS, _PROGRAM_WORDS, _VOLT_WORDS, _EXAMPLE, _COUNT_Q, _LIST_Q, _PURPOSE, _CATALOG_AXIS, _PINRULE_Q, _LED_Q, _CALC_Q,
)


class SensorsMixin:
    def sensor_record_text(self, sensor_ids: list[str], kit_ids: list[str] | None = None, wiring: bool = True, limit: int = 2, blocks: bool = True) -> str:
        """The sensor record(s) as model context: what it is, its connection per kit (with the dataset's notes and warnings), the kit pin lists that
        apply, and its blocks. Nothing here is invented: every line is a field of knowledge/sensors/*.yaml or knowledge/kits/*.yaml."""
        out: list[str] = []
        for sid in sensor_ids[:limit]:
            s = self.k.sensors[sid]
            what = s.working or s.description
            if not blocks:   # an ideas question: one sentence of what it is is enough, and leaves room for the answer
                what = re.split(r"(?<=[.!?])\s+", what.strip())[0]
            lines = [f"SENSOR RECORD: {s.name} ({self._cat(s)}, {s.interface}).", f"What it is: {what}"]
            bl = [b for b in self._sheet if b.sensor == s.id]
            if bl and blocks:   # before the wiring: when a prompt must be cut to its budget, the end (pin lists) goes first
                lines.append("Blocks (ESP32 block editor): " + "; ".join(f"{b.title}: {b.description}" for b in bl))
            used: set[str] = set()
            for kc in (s.kit_connections if wiring else []):
                if kit_ids and kc.kit not in kit_ids:
                    continue
                used.add(kc.kit)
                pins = "; ".join(f"{p.pin} -> {p.connects_to}" for p in kc.pins) or "no pins listed"
                lines.append(f"Connection to the {self._kit_short(kc.kit)}" + (f" ({kc.interface})" if kc.interface and kc.interface.lower() not in ("none", "-") else "") + f": {pins}."
                             + (f" {kc.note}" if kc.note else "") + (f" Warning: {kc.warning}" if kc.warning else ""))
                kit = self.k.kits.get(kc.kit)
                rule = next((r for r in (kit.pin_rules if kit else []) if r.name == {"digital": "digital", "analog": "analog", "I2C": "i2c", "UART": "uart"}.get(kc.interface, "")), None)
                if rule:
                    lines.append(f"Pins of the {self._kit_short(kc.kit)} for this interface ({rule.name}): {', '.join(rule.pins)}.")
            if not used and wiring:
                lines.append("No connection to the asked kit is documented.")
            out.append("\n".join(lines))
        return "\n\n".join(out)

    def example_sensors(self, n: int = 5) -> list[str]:
        """Sensor names for a "which sensor do you mean?" question, taken from the sensor records."""
        return [s.name.split(" (")[0] for s in self.k.sensors.values() if s.kit_connections and s.name][: max(0, n)]

    def explain_notes(self, sensor_id: str) -> str:
        """What is DOCUMENTED about the sensor, without pins or wiring: the model explains the formula from general physics around it."""
        s = self.k.sensors[sensor_id]
        lines = [f"SENSOR NOTES: {s.name} ({self._cat(s)}).", f"Working (from the sensor list): {s.working or s.description}"]
        if s.how_it_measures:
            lines.append("How the block code measures: " + " ".join(s.how_it_measures))
        bl = [b for b in self._sheet if b.sensor == s.id]
        if bl:
            lines.append("Blocks: " + "; ".join(f"{b.title}: {b.description}" for b in bl))
        if s.variables:
            lines.append("Variables: " + ", ".join(s.variables))
        return "\n".join(lines)

    # ---- sensor catalog (sensor list + gateway dataset) -------------------------------------------------
    def _kit_short(self, kit_id: str) -> str:
        return self.k.kits[kit_id].name.split(" (")[0]

    @staticmethod
    def _cat(s) -> str:
        return s.category.lower() if s.category not in ("", "-") else "sensor"

    def _lesson_sensors(self) -> set[str]:
        return {a.circuit.sensor for a in self.apps.values()}

    def _catalog_answer(self, message: str, e: Entities) -> AppAnswer | None:
        msg = message
        if _LED_Q.search(msg):
            return None  # "LED 1 / led_2" are the lesson's LEDs
        sensors = [x for x in e.sensors if self.k.sensors[x].kit_connections]
        if sensors == ["relay_module"] and _PINRULE_Q.search(msg):
            return self._pin_rules(msg, e.kits)  # "which pins are the relay pins" is about the kit, not the relay module
        if sensors:
            sid = sensors[0]
            s = self.k.sensors[sid]
            pr = self.pin_role(msg, s)
            if pr:
                return pr
            esp_only = e.kits == ["esp32_kit"]
            if sid in self._lesson_sensors() and (not e.kits or esp_only):
                return None  # the lesson's own wiring (verified diagram) is answered by the application
            if _VOLT_Q.search(msg) and not _TROUBLE.search(msg) and not self._uncovered(msg, _VOLT_WORDS):
                return self._sensor_voltage(s, e.kits)
            wiring = _WIRING.search(msg)
            if wiring and not _STEPS.search(msg) and not _CODE.search(msg) and not self._uncovered(msg, _CONNECT_WORDS | _ABOUT_WORDS | _PROGRAM_WORDS):
                return self._sensor_guide(s, e.kits, what=bool(re.search(r"\bexplain\b|\bdescribe\b|\btell me about\b|\bwhat (?:is|are)\b|\bhow (?:does|do)\b[^?.!]{0,40}\bwork", msg, re.I)),
                                          connect=True, program=bool(re.search(r"\bblocks?\b|\bprogram\b|\bcode\b|\bsteps?\b|\bbuild\b|\bcreate\b|\bmake\b|\bproject\b|\bapplication\b", msg, re.I)))
            fact = self._sensor_fact(None, e, msg)
            if fact:
                return fact
            if _EXAMPLE.search(msg) or (_CODE.search(msg) and s.example_code and sid not in self._lesson_sensors() and not s.blocks):
                return self._sensor_example(s)
            if _ABOUT.search(msg) and not _TROUBLE.search(msg) and not _CALC_Q.search(msg) and not _HOW_WORKS.search(msg) and not self._uncovered(msg, _ABOUT_WORDS):   # "what is it USED FOR" is for the model   # formula / calculation questions go to the explain mode
                return self._sensor_about(s, e.kits)
            return None
        if _PINRULE_Q.search(msg):
            return self._pin_rules(msg, e.kits)
        if _COUNT_Q.search(msg) and not (e.sensors or e.blocks or e.applications) and not _BUILD.search(msg):
            return self._sensor_count(msg)
        if _LIST_Q.search(msg) and not (e.sensors or e.blocks or e.applications) and not _BUILD.search(msg) and not self.purpose_list_q(msg):   # a kit named alone ("what sensors are in the kit") is still the catalog
            return self._sensor_list(msg)
        return None

    def purpose_list_q(self, msg: str) -> bool:
        """"which sensors can I use for a smart parking system": parts for a purpose (model picks from the parts list), not the catalog of the kit."""
        return bool(_LIST_Q.search(msg) and _PURPOSE.search(msg) and not _CATALOG_AXIS.search(msg))

    def _voltage_verdict(self, s, asked: str) -> str | None:
        """"Can I power it with 3.3V?": Yes / No from the sensor's VCC rows (per kit); None when the data does not say."""
        want = float(asked)
        yes, no, unclear = [], [], []
        for kc in s.kit_connections:
            pin = next((p for p in kc.pins if re.fullmatch(r"(?i)vcc|vin|v\+|vdd|power", p.pin.strip())), None)
            if not pin:
                continue
            kit = self._kit_short(kc.kit)
            volts = {float(v) for v in re.findall(r"(\d+(?:\.\d+)?)\s?V\b", pin.connects_to, re.I)} | ({3.3} if re.search(r"3v3", pin.connects_to, re.I) else set())
            if not volts or re.search(r"verify|not documented", pin.connects_to, re.I):
                unclear.append(f"On the {kit} the module's voltage is not documented: check the label on the module first.")
            elif want in volts:
                yes.append(f"On the {kit} the VCC pin connects to **{pin.connects_to}**.")
            else:
                no.append(f"On the {kit} the VCC pin connects to **{pin.connects_to}**, not {asked}V.")
        name = s.name.split(" (")[0]
        if yes:
            return f"**Yes.** The {name} can be powered with {asked}V. " + " ".join([*yes, *no, *unclear])
        if no and not unclear:
            return "**No.** " + " ".join(no) + " Ask your teacher before using another voltage."
        return None

    # ---- "what does the DATA pin do", "where does the VCC wire go": a short answer about ONE pin ------------------------------
    _PIN_GROUPS = {
        "power": ({"vcc", "vin", "5v", "3v3", "v+", "vdd"}, "the **power** pin: the sensor takes the energy it needs to run from here"),
        "ground": ({"gnd", "ground"}, "the **ground** pin (0V): the return path for the current, always connected to the controller's GND"),
        "signal": ({"data", "signal", "do", "d0", "out", "dt"}, "the **signal** pin: it sends the sensor's reading (HIGH or LOW) to the controller"),
        "analog": ({"ao", "a0"}, "the **analog output**: it sends a changing value (a number), not only HIGH or LOW"),
        "trig": ({"trig", "trigger"}, "the **trigger** pin: the controller sends a short pulse here to start one distance measurement"),
        "echo": ({"echo"}, "the **echo** pin: the sensor sends back a pulse here; how long it lasts tells the distance"),
        "sda": ({"sda"}, "the I2C **data** line: sensor and controller exchange data on it"),
        "scl": ({"scl"}, "the I2C **clock** line: it keeps sensor and controller in step"),
        "tx": ({"tx"}, "the UART **transmit** pin: it sends data out (it goes to the other side's RX)"),
        "rx": ({"rx"}, "the UART **receive** pin: it takes data in (it comes from the other side's TX)"),
        "sck": ({"sck"}, "the **clock** pin of the weight sensor's data link"),
    }

    def pin_role(self, msg: str, s) -> AppAnswer | None:
        """One pin of the sensor in focus: what it is for and where it goes in each kit (0 tokens)."""
        word = re.search(r"\b(vcc|vin|gnd|ground|data|signal|trig|trigger|echo|sda|scl|tx|rx|dt|sck|d0|ao|a0)\b", msg, re.I)
        asks = re.search(r"\bwhat (?:does|do|is|are)\b|\bwhere (?:does|do|should|will|to)\b|\b(?:and|what about|how about)\s+(?:the\s+)?\w+\s+(?:pin|wire)\b", msg, re.I)
        if not word or not asks or re.search(r"\bwhich pin\b|\bhow (?:do|to|can)\b|\bsteps?\b|\bwhy\b", msg, re.I):
            return None
        w = word.group(1).lower()
        group = next(((k, v) for k, v in self._PIN_GROUPS.items() if w in v[0]), None)
        if not group:
            return None
        aliases, role = group[1]
        lines = []
        for kc in s.kit_connections:
            pin = next((p for p in kc.pins if p.pin.strip().lower() in aliases), None)
            if pin:
                lines.append(f"- **{self._kit_short(kc.kit)}**: {pin.pin} \u2192 {self._plain_target(pin.connects_to)}")
        name = s.name.split(" (")[0]
        text = f"**{word.group(1).upper()}** is {role}."
        if lines:
            text += f"\n\nOn the {name}:\n" + "\n".join(lines)
        text += f"\n\nSay \"how do I connect the {name.lower()}\" for the full connection steps."
        return AppAnswer("pin_role", text, [f"{s.name} > Sensor details"])

    def _digital_hint(self, s, kit_id: str) -> str:
        rule = next((r for r in self.k.kits[kit_id].pin_rules if r.name == {"digital": "digital", "analog": "analog"}.get(s.interface, "")), None)
        return f" ({rule.name} pins: {', '.join(rule.pins)})" if rule and rule.name in ("digital", "analog") else ""

    # ---- structured sensor guide: what it is, how to connect, how it fits the block program ------------------------------
    def _guide_connect(self, s, kit_ids: list[str]) -> tuple[str, list[str]]:
        """"How to connect" section: one block per kit with a bullet per pin. Returns (markdown, source names)."""
        shown = [kc for kc in s.kit_connections if not kit_ids or kc.kit in kit_ids]
        parts = []
        for kc in shown:
            head = f"**{self._kit_short(kc.kit)}**" + (f" ({kc.interface})" if kc.interface and kc.interface.lower() not in ("none", "-") else "")
            steps = self._connector_steps(s, kc)
            if steps:
                parts.append(head + "\n" + steps)
                continue
            pins = "\n".join(f"- **{p.pin}** \u2192 {self._plain_target(p.connects_to)}" + (f" ({p.note})" if p.note else "") for p in kc.pins) or "- no pins are given"
            extra = []
            hint = self._digital_hint(s, kc.kit)
            if hint:
                extra.append(f"Usable {hint.strip()[1:-1]}")
            if kc.note:
                extra.append(f"Note: {kc.note.rstrip('.')}.")
            if kc.warning:
                extra.append(f"Warning: {self._plain_warning(kc.warning)}")
            parts.append(head + "\n" + pins + ("\n\n" + "\n\n".join(extra) if extra else ""))
        missing = [x for x in ("esp32_kit", "govator_controller_pi") if x not in {kc.kit for kc in shown} and (not kit_ids or x in kit_ids)]
        if missing:
            parts.append("**Not documented:** " + ", ".join(self._kit_short(x) for x in missing) + " (this sensor's connection for that kit is not in my files).")
        if not kit_ids and len(shown) > 1:
            parts.append("Tell me which kit you use if you want only one.")
        return "\n\n".join(parts), [f"{s.name} > Sensor details"]

    @staticmethod
    def _plain_target(t: str) -> str:
        """The dataset's "Available digital GPIO" is a category, not a place: say where the wire goes."""
        return "a free digital GPIO connector (its Signal pin)" if t.strip().lower() == "available digital gpio" else t

    @staticmethod
    def _plain_warning(w: str) -> str:
        return w.replace(_SHIFT_RULE, _SHIFT_PLAIN)

    def _connector_steps(self, s, kc) -> str:
        """A row that says only "<signal> -> Available digital GPIO" (the gateway dataset): numbered steps a student can follow, from the
        row's note (what the connector provides) and the kit's pin list. Nothing is added that the record does not say."""
        if not kc.pins or not all(p.connects_to.lower().startswith("available ") for p in kc.pins):
            return ""
        note = kc.note or ""
        rule = next((r for r in self.k.kits[kc.kit].pin_rules if r.name == "digital"), None) if kc.kit in self.k.kits else None
        where = "a free digital GPIO connector" + (f" ({', '.join(rule.pins)})" if rule else "")
        m = re.search(r"provides ([^.]+?)\.", note)
        conn = [x.strip() for x in re.split(r",|\band\b", m.group(1)) if x.strip()] if m else []
        steps = [f"Plug the sensor into {where}."]
        steps += [f"**{p.pin}** \u2192 the connector's **Signal** pin." for p in kc.pins]
        power = [x for x in conn if x.lower() != "signal"]
        if power:
            line = "Power: the connector's " + " and ".join(f"**{x}**" for x in power) + "."
            if re.search(r"not documented|verify the module voltage", note, re.I):
                v = next((x for x in power if re.match(r"\d", x)), "")
                line += (" The module's working voltage is not documented, so check the voltage printed on the module first"
                         + (f"; if it is not a {v} module, ask your teacher before switching on." if v else "."))
            steps.append(line)
        out = "\n".join(f"{i}. {t}" for i, t in enumerate(steps, 1))
        extra = [x for x in re.split(r"(?<=\.)\s+", note) if x and not re.search(r"provides|not documented|verify the module voltage", x, re.I)]
        if extra:
            out += "\n\nNote: " + " ".join(extra)
        if kc.warning:
            out += "\n\nWarning: " + self._plain_warning(kc.warning)
        return out

    def _sensor_voltage(self, s, kit_ids: list[str]) -> AppAnswer:
        """"What voltage does X need": the power rows of each kit's record, labelled by kit. A voltage that is not documented is said so."""
        name = s.name.split(" (")[0]
        shown = [kc for kc in s.kit_connections if not kit_ids or kc.kit in kit_ids]
        src = [f"{s.name} > Sensor details"]
        if not shown:
            return AppAnswer("not_documented", f"I don't have that detail yet: the {name}'s voltage is not in my files for that kit. Check the label on the module or ask your teacher.", src, grounded=True)
        out = [f"## {name}: voltage"]
        for kc in shown:
            kit = f"**{self._kit_short(kc.kit)}:** "
            pwr = [p for p in kc.pins if re.match(r"(?i)^(?:vcc|vin|v\+|vdd|power|\+?\d+(?:\.\d+)?v)$", p.pin)]
            gnd = [p for p in kc.pins if re.match(r"(?i)^gnd$", p.pin)]
            note = kc.note or ""
            if pwr:
                txt = ", ".join(f"{p.pin} \u2192 {p.connects_to}" for p in pwr + gnd) + "."
            elif re.search(r"not documented|verify the module voltage", note, re.I):
                m = re.search(r"provides ([^.]+?)\.", note)
                conn = [x.strip() for x in re.split(r",|\band\b", m.group(1)) if x.strip() and x.strip().lower() != "signal"] if m else []
                txt = ("the module's working voltage is not documented. " + (f"The connector gives {' and '.join(conn)}. " if conn else "")
                       + "Check the voltage printed on the module before you connect it.")
            else:
                txt = "not documented in my files."
            if kc.warning:
                txt += " " + self._plain_warning(kc.warning)
            out.append(kit + txt)
        if not kit_ids and len(shown) > 1:
            out.append("Tell me which kit you use if you want only one.")
        return AppAnswer("sensor_voltage", "\n\n".join(out), src, grounded=True)

    def _guide_program(self, s) -> str:
        """"Typical program" section from the block sheet: Start, Use [sensor], the sensor's own blocks in order, then use the reading."""
        bl = [b for b in self._sheet if b.sensor == s.id]
        if not bl:
            return ""
        use = next((b for b in self._sheet if b.title.startswith("Use [")), None)
        steps = []   # the Start block is only a reader's marker: the program works without it, so it is not a step
        if use:
            steps.append(f"**Use [sensor]** (Common Actions): {use.description} Pick the {s.name.split(' (')[0]} in the dropdown if it is listed.")
        steps += [f"**{b.title}**: {b.description}" for b in bl]
        steps.append("Use the reading: keep it in a variable (Variables \u203a Set \u2026 to) and show it with a Print block (Text \u203a Print), or send it to the mobile app with a Print text to mobile block (Mobile).")
        return "\n".join(f"{i}. {t}" for i, t in enumerate(steps, 1))

    def _sensor_guide(self, s, kit_ids: list[str], what: bool = False, connect: bool = True, program: bool = False) -> AppAnswer:
        """Only the parts the student asked for: what it is, how to connect it, the block program. Nothing else."""
        name = s.name
        if connect and kit_ids and not [kc for kc in s.kit_connections if kc.kit in kit_ids]:
            return AppAnswer("not_documented", f"I don't have that detail yet: the {name} has no documented connection for "
                             + " or ".join(self._kit_short(x) for x in kit_ids) + ". Please ask your teacher.", [f"{name} > Sensor details"], grounded=True)
        src = [f"{name} > Sensor details"]
        out = [f"## {name}", f"{self._cat(s).capitalize()}" + (f" \u00b7 {s.interface} interface" if s.interface not in ("none", "") else "")]
        if what:
            out += ["### What it is", s.working or s.description]
        if connect and s.kit_connections:
            out += ["### How to connect", self._guide_connect(s, kit_ids)[0]]
        prog = self._guide_program(s) if program else ""
        if prog:
            out += ["### Typical program in the ESP32 block editor", prog]
            src.append(f"Blocks: Sensors-ESP32 > {next(b.sub_category for b in self._sheet if b.sensor == s.id)}")
        return AppAnswer("sensor_about" if what and not connect else "sensor_connect", "\n\n".join(out), src)

    def _sensor_about(self, s, kit_ids: list[str]) -> AppAnswer:
        return self._sensor_guide(s, kit_ids, what=True, connect=False)

    def _sensor_example(self, s) -> AppAnswer:
        files = [(self._kit_short(kc.kit), kc.example_code) for kc in s.kit_connections if kc.example_code] or ([("sensor list", s.example_code)] if s.example_code else [])
        text = (f"**Example programs for the {s.name}**\n\n" + "\n".join(f"- {k}: {f}" for k, f in files)
                + "\n\nI don't have their code, so I can't show it." if files else f"The sensor lists give no example program for the {s.name}. I don't have that detail yet.")
        return AppAnswer("sensor_example", text, [f"{s.name} > Sensor details"])

    def _pin_rules(self, msg: str, kit_ids: list[str]) -> AppAnswer:
        wanted = [w for w in ("digital", "analog", "i2c", "uart", "relay", "keypad", "motor", "stepper") if re.search(rf"\b{w}\b", msg, re.I)]
        if re.search(r"\b(?:sda|scl)\b", msg, re.I) and "i2c" not in wanted:
            wanted.append("i2c")
        if re.search(r"\b(?:rx|tx)\b", msg, re.I) and "uart" not in wanted:
            wanted.append("uart")
        kits = [self.k.kits[x] for x in (kit_ids or list(self.k.kits)) if x in self.k.kits and self.k.kits[x].pin_rules]
        lines, src = [], []
        for kit in kits:
            rules = [r for r in kit.pin_rules if not wanted or any(w in r.name for w in wanted)]
            block = [f"### {self._kit_short(kit.id)}"]
            if re.search(r"\bwiring rules\b", msg, re.I) and kit.wiring_rules:
                block.append("**Wiring rules**\n" + "\n".join(f"{n}. {r}" for n, r in enumerate(kit.wiring_rules, 1)))
            if rules:
                block.append("\n".join(f"- **{r.name}**: {', '.join(r.pins)}" + (f" ({r.note})" if r.note else "") for r in rules))
            if len(block) > 1:
                lines.append("\n\n".join(block))
            src.append(f"Kit: {kit.name}")
        if not lines:
            return AppAnswer("not_documented", NOT_DOCUMENTED, src or ["kits"])
        return AppAnswer("pin_rules", "\n\n".join(lines) + ("\n\nTell me which kit you use if you want only one." if len(kits) > 1 and not kit_ids else ""), src)

    def _sensor_count(self, msg: str) -> AppAnswer:
        """How many sensors / modules the kit documents, and how they split (0 tokens). A word like "I2C" or "actuators" narrows the count."""
        iface_words = {"i2c": "I2C", "uart": "UART", "analog": "analog", "digital": "digital", "usb": "USB", "relay": "relay"}
        want_if = [v for w, v in iface_words.items() if re.search(rf"\b{w}\b", msg, re.I)]
        outs_only = bool(re.search(r"\bactuators?\b|\boutputs?\b", msg, re.I))
        items = [x for x in self.k.sensors.values() if x.kit_connections or x.working]
        if want_if:
            items = [x for x in items if x.interface in want_if]
        if outs_only:
            items = [x for x in items if x.category == "Output" or not x.category]
        what = ("I2C " if want_if == ["I2C"] else "") + ("actuators and output modules" if outs_only else "sensors and modules")
        if want_if and want_if != ["I2C"]:
            what = f"{' / '.join(want_if)} {what}"
        lines = []
        for cat in ("Input", "Output"):
            sub = [x for x in items if x.category == cat]
            if sub:
                by = {}
                for x in sub:
                    by[x.interface] = by.get(x.interface, 0) + 1
                lines.append(f"- **{cat}**: {len(sub)} ({', '.join(f'{k} {v}' for k, v in sorted(by.items()))})")
        other = [x for x in items if x.category not in ("Input", "Output")]
        if other:
            lines.append(f"- **Other**: {len(other)}")
        return AppAnswer("sensor_count", f"There are **{len(items)}** {what} documented for the kit:\n\n" + "\n".join(lines)
                         + "\n\nSay \"list all the sensors\" and I'll name each one.", ["Sensor list"])

    def _sensor_list(self, msg: str) -> AppAnswer:
        iface_words = {"i2c": "I2C", "uart": "UART", "analog": "analog", "digital": "digital", "usb": "USB", "relay": "relay"}
        want_if = [v for w, v in iface_words.items() if re.search(rf"\b{w}\b", msg, re.I)]
        want_cat = "Output" if re.search(r"\bactuators?|\boutputs?\b", msg, re.I) else ("Input" if re.search(r"\binput (?:sensors|devices)\b|\binputs\b", msg, re.I) else "")
        items = [s for s in self.k.sensors.values() if s.kit_connections or s.working]
        if want_if:
            items = [s for s in items if s.interface in want_if]
        if want_cat:
            items = [s for s in items if s.category == want_cat or not s.category]
        groups: dict[str, list[str]] = {}
        for s in items:
            groups.setdefault(f"{s.category if s.category not in ('', '-') else 'Other'} - {s.interface}", []).append(s.name)
        text = f"**{len(items)} documented**\n\n" + "\n\n".join(f"**{g}**\n{', '.join(sorted(n))}" for g, n in sorted(groups.items()))
        return AppAnswer("sensor_list", text + "\n\nAsk me how any of them works or connects.", ["Sensor list"])
