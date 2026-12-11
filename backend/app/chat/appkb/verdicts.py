"""Hazard replies and the yes/no lead of a template answer."""
import re
from app.guardrails.hazard import detect_hazard
from app.chat.appkb.common import (
    Entities, AppAnswer, _POWER_YN, _NEED_Q, _EXISTS_Q, _IFACE_Q, _CAN_CONNECT_Q,
)


class VerdictsMixin:
    def hazard_answer(self, message: str, e: Entities) -> AppAnswer | None:
        found = detect_hazard(message)
        if not found:
            return None
        hz, is_question = found
        if is_question:
            head, body = "## \u26d4 No, do not do this", hz.never
        elif hz.fire:
            head, body = "## \u26d4 Get away and tell an adult now", hz.fix
        elif hz.id == "shock":
            head, body = "## \u26d4 Tell an adult right now", hz.fix
        else:
            head, body = "## \u26d4 Stop! Unplug the power now", hz.fix
        out = [head, body]
        sensors = [self.k.sensors[x] for x in e.sensors if x in self.k.sensors and self.k.sensors[x].kit_connections]
        if hz.id in ("short_circuit", "power_to_signal", "overvoltage"):
            if sensors:
                connect, _src = self._guide_connect(sensors[0], e.kits)
                out += [f"### The correct wiring for the {sensors[0].name.split(' (')[0]}", connect]
            else:
                out += ["### The simple rule", "- **GND** \u2192 GND (ground) only\n- **VCC** \u2192 the voltage written for your sensor (3.3V or 5V)\n- **Signal / data wire** \u2192 a GPIO pin\n\nTell me which sensor you use and I will show its exact wiring."]
        return AppAnswer("safety_stop", "\n\n".join(out), ["Safety rules"], grounded=True)

    # ---- yes / no questions: the verdict first, then the details -------------------------------------------------------
    @staticmethod
    def _lower_first(t: str) -> str:
        return t[:1].lower() + t[1:] if t and not t[:2].isupper() else t

    def _need_verdict(self, b) -> str:
        """"Do I need the X block?" from the block's group and purpose (the sheet does not say 'required', so this follows how the group is built)."""
        t, d = b.title, b.description.rstrip(".")
        if b.category != "Sensors-ESP32" and b.title not in ("Start", "Use [Sensor]"):
            return f"**It depends.** Use the {t} block only if your program needs it: {self._lower_first(d)}."
        if t == "Start":
            return f"**No.** {d}."   # the course owner: Start is for the reader, the code works without it
        if t.startswith("Use ["):
            return f"**Yes.** {d}."
        if "several" in d or "(named)" in t:
            return f"**No, not for a single device.** {d}. The simpler block in the same group does the job for one."
        if re.match(r"(?:Set |Initialize|Take Picture)", t):
            return f"**Yes.** This is the set-up block of the group: {self._lower_first(d)}. The other blocks of the group need it first."
        if t.startswith("Calculate") or "Calculate" in t:
            return f"**Yes.** {d}. Put it before the block that gets the result."
        if re.match(r"(?:Get|Read)\b", t):
            return f"**Yes, if you want the reading.** {d}."
        return f"**It depends on your project.** {d}."

    def _yes_no_lead(self, msg: str, e: Entities) -> str | None:
        """One line that answers a yes/no question, or None when the files cannot decide it."""
        # a) "Do I need the Calculate Distance block?"
        if self._sheet and _NEED_Q.search(msg):
            named = self.find_blocks(msg, e)
            if named and len({b.sub_category for b in named}) == 1:
                verdicts = [self._need_verdict(b) for b in named]
                if len({v.split("**")[1] for v in verdicts}) == 1:
                    b0 = named[0]
                    grp = self._group(b0.category, b0.sub_category)
                    return verdicts[0] + f"\n\n**Where:** {self._place(b0)} (block {grp.index(b0) + 1} of {len(grp)})."
        # b) "Is there a block for the buzzer?" / "Does the LoRa have blocks?"
        if self._sheet and _EXISTS_Q.search(msg):
            subs = self._subs_for(self.detect(msg), msg)
            if subs:
                n = sum(len(self._group(self._sheet_cat(x), x)) for x in subs)
                titles = ", ".join(b.title for x in subs for b in self._group(self._sheet_cat(x), x))
                return f"**Yes.** The {' and '.join(subs)} has {n} block{'s' if n != 1 else ''} in the block editor: {titles}."
        sensors = [self.k.sensors[x] for x in dict.fromkeys([*self.detect(msg).sensors, *e.sensors]) if x in self.k.sensors]
        # b2) "Can I power it with 3.3V?": decided by the sensor's VCC rows in the kit data
        vm = _POWER_YN.search(msg)
        if vm and sensors:
            verdict = self._voltage_verdict(sensors[0], vm.group(1))
            if verdict:
                return verdict
        # c) "Does the pulse oximeter use I2C?"
        m = _IFACE_Q.search(msg)
        if m and sensors and re.match(r"^\W*(?:do|does|is|are)\b", msg, re.I):
            s0, want = sensors[0], m.group(1)
            have = {s0.interface.lower(), *(kc.interface.lower() for kc in s0.kit_connections if kc.interface)} - {"none", "-", ""}
            if have:
                if want.lower() in have:
                    per_kit = "; ".join(f"{self._kit_short(kc.kit)}: {kc.interface}" for kc in s0.kit_connections if kc.interface)
                    return f"**Yes.** The {s0.name.split(' (')[0]} uses {want.upper() if want.lower() in ('i2c', 'uart', 'usb') else want.lower()}" + (f" ({per_kit})." if len(have) > 1 and per_kit else ".")
                return f"**No.** The {s0.name.split(' (')[0]} uses {', '.join(sorted(h.upper() if h in ('i2c', 'uart', 'usb') else h for h in have))}, not {want.upper() if want.lower() in ('i2c', 'uart', 'usb') else want.lower()}."
        # d) "Can I connect the ultrasonic sensor to the ESP32 kit?"
        if sensors and _CAN_CONNECT_Q.search(msg) and sensors[0].kit_connections:
            s0, kits = sensors[0], self.detect(msg).kits
            have = [kc.kit for kc in s0.kit_connections]
            if kits:
                if kits[0] in have:
                    return f"**Yes.** The {s0.name.split(' (')[0]} is documented for the {self._kit_short(kits[0])}."
                return f"**I can't confirm that.** The {s0.name.split(' (')[0]} has no documented connection for the {self._kit_short(kits[0])}."
            return f"**Yes.** The {s0.name.split(' (')[0]} is documented for: " + ", ".join(self._kit_short(k) for k in have) + "."
        return None
