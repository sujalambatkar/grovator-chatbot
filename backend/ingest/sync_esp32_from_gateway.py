"""Make the ESP32 kit rows of knowledge/sensors/*.yaml say exactly what the gateway dataset says.

The gateway dataset (knowledge_src/hardware/grovator-esp32-gateway.json) is the confirmed source for the ESP32 kit's pins, connectors and
warnings (decision D103). The ESP sensor list (the old source of those rows) only contributes what the dataset lacks: the example program
names and the lesson diagram's note. No voltage is invented: the dataset says "verify the module voltage" and warns about 5V signals.

Run:  python -m ingest.sync_esp32_from_gateway [--dry-run]
"""
import json
import sys
from pathlib import Path

import yaml

BACKEND = Path(__file__).resolve().parent.parent
GW = BACKEND / "knowledge_src" / "hardware" / "grovator-esp32-gateway.json"
SENSORS = BACKEND / "knowledge" / "sensors"
SHIFT_RULE = "Do not assume 5V signals are safe for ESP32 GPIOs; use level shifting when required."   # wiring rule of the dataset
MOTOR_WARNING = ("The motor connector gives 9 to 12V depending on the supplied power. Connect only the {what} there, never a sensor or a GPIO pin, "
                 "and observe current and voltage limits.")
INTERFACE = {"digital": "digital", "digital control": "digital", "i2c": "I2C", "dedicated": "dedicated", "motor": "motor", "stepper": "stepper", "usb": "USB"}   # the dataset decides the interface (a pump is on the motor interface, never "digital")


def gateway_pins(dev: dict) -> list[dict]:
    if "pins" in dev:
        return [{"pin": p, "connects_to": v} for p, v in dev["pins"].items()]
    if "signal" in dev:
        return [{"pin": dev["signal"], "connects_to": dev["connect_to"]}]
    return [{"pin": "connection", "connects_to": dev["connect_to"]}]


def esp_note(gw: dict, dev: dict) -> str:
    ifc = dev["interface"]
    if ifc == "digital" and "pins" not in dev:
        conn = ", ".join(gw["interfaces"]["digital_gpio"]["connector"][:-1]) + " and " + gw["interfaces"]["digital_gpio"]["connector"][-1]
        return f"The digital GPIO connector provides {conn}. The module's operating voltage is not documented: verify the module voltage."
    if ifc in ("digital", "digital control"):
        return "The digital GPIO connector provides Signal, 5V and GND."
    if ifc == "i2c":
        c = gw["interfaces"]["i2c"]
        return f"The I2C connector provides {', '.join(c['connector'])} (SDA {c['SDA']}, SCL {c['SCL']})."
    return ""


def esp_warning(gw: dict, sid: str, key: str, dev: dict) -> str:
    parts = []
    if dev.get("warning"):
        parts.append(dev["warning"])
    if sid in ("dc_motor", "water_pump"):
        parts.append(MOTOR_WARNING.format(what="motor" if sid == "dc_motor" else "pump"))
    if sid == "stepper_motor":
        parts.append("The stepper connector is internally connected to the motor interface (9 to 12V depending on the supplied power). "
                     "Connect only the stepper motor there, never a sensor or a GPIO pin.")
    if dev["interface"] in ("digital", "digital control", "i2c") and SHIFT_RULE not in " ".join(parts):
        parts.append(SHIFT_RULE)
    return " ".join(parts)


def sync(dry: bool = False) -> int:
    gw = json.loads(GW.read_text(encoding="utf-8"))
    by_key = {}
    docs = {}
    for p in sorted(SENSORS.glob("*.yaml")):
        d = yaml.safe_load(p.read_text(encoding="utf-8"))
        docs[p] = d
        if d.get("gateway_key") in gw["devices"]:
            by_key[d["gateway_key"]] = p
    missing = sorted(set(gw["devices"]) - set(by_key))
    if missing:
        raise SystemExit(f"gateway devices without a sensor record: {missing}")
    changed = 0
    for key, p in by_key.items():
        d, dev = docs[p], gw["devices"][key]
        row = next((c for c in d["kit_connections"] if c["kit"] == "esp32_kit"), None)
        if row is None:
            row = {"kit": "esp32_kit"}
            d["kit_connections"].append(row)
        note = esp_note(gw, dev)
        if d["id"] == "pulseoximeter_max30102":
            note = (note + " The pulse oximeter's example circuit diagram wires VIN to 3.3V.").strip()
        new = {**row, "interface": INTERFACE.get(dev["interface"], dev["interface"]), "pins": gateway_pins(dev), "note": note,
               "warning": esp_warning(gw, d["id"], key, dev), "source": {"file": "grovator-esp32-gateway.json", "where": f"devices.{key}"}}
        new.setdefault("example_code", "")
        if new != row:
            row.clear()
            row.update(new)
            changed += 1
            if not dry:
                p.write_text(yaml.safe_dump(d, sort_keys=False, allow_unicode=True, width=140), encoding="utf-8")
    print(f"{'would update' if dry else 'updated'} {changed} sensor files from the gateway dataset")
    return 0


if __name__ == "__main__":
    sys.exit(sync("--dry-run" in sys.argv))
