"""Task 2: ONE source of truth for the ESP32 kit wiring. The gateway dataset (knowledge_src/hardware/*.json) is confirmed; the sensor YAML
records carry exactly its pins, plus only what it lacks (example program names). No 3.3V/5V choice is invented: "verify the module voltage"."""
import json
import re
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).resolve().parents[1]
GW = json.loads((ROOT / "knowledge_src" / "hardware" / "grovator-esp32-gateway.json").read_text(encoding="utf-8"))
SENSORS = {p.stem: yaml.safe_load(p.read_text(encoding="utf-8")) for p in (ROOT / "knowledge" / "sensors").glob("*.yaml")}
BY_KEY = {s["gateway_key"]: sid for sid, s in SENSORS.items() if s.get("gateway_key") in GW["devices"]}


def json_pins(key):
    dev = GW["devices"][key]
    if "pins" in dev:
        return [(p, v) for p, v in dev["pins"].items()]
    if "signal" in dev:
        return [(dev["signal"], dev["connect_to"])]
    return [("connection", dev["connect_to"])]


def esp_row(sid):
    return next(c for c in SENSORS[sid]["kit_connections"] if c["kit"] == "esp32_kit")


def test_every_gateway_device_has_a_sensor_record():
    assert set(BY_KEY) == set(GW["devices"]), sorted(set(GW["devices"]) - set(BY_KEY))


@pytest.mark.parametrize("key", sorted(GW["devices"]))
def test_the_esp32_row_of_each_sensor_is_exactly_the_gateway_dataset(key):
    row = esp_row(BY_KEY[key])
    assert [(p["pin"], p["connects_to"]) for p in row["pins"]] == json_pins(key), key


def test_no_controller_wording_and_no_invented_voltage_on_the_esp32_rows():
    for key in GW["devices"]:
        row = esp_row(BY_KEY[key])
        text = json.dumps(row)
        assert "of the controller" not in text, key
        assert "3.3V or 5V" not in text and "3-5V" not in text and "3.3-5V" not in text, key


@pytest.mark.parametrize("key", [k for k, d in GW["devices"].items() if d["interface"] in ("digital", "digital control", "i2c")])
def test_digital_and_i2c_rows_carry_the_voltage_and_level_shifting_guidance(key):
    row = esp_row(BY_KEY[key])
    blob = (row.get("note", "") + " " + row.get("warning", "")).lower()
    assert "level shifting" in blob, key
    if GW["devices"][key]["interface"] in ("digital",) and "pins" not in GW["devices"][key]:
        assert "verify the module voltage" in blob, key


def test_the_device_warnings_of_the_dataset_are_kept():
    assert "Verify ECHO signal voltage compatibility" in esp_row("ultrasonic_sensor")["warning"]
    assert "external supply" in esp_row("servo_motor")["warning"]


@pytest.mark.parametrize("key", sorted(GW["devices"]))
def test_the_esp32_row_interface_is_the_datasets(key):
    """27 Nov live run: the pump row said "digital" (stale), so the model called the digital GPIO pins the pump's "motor interface"."""
    want = {"digital control": "digital", "i2c": "i2c", "usb": "usb"}.get(GW["devices"][key]["interface"], GW["devices"][key]["interface"])
    assert esp_row(BY_KEY[key])["interface"].lower() == want, key
