"""The bot never tells a student to do a dangerous thing, in any answer (27 Dec live test: 'Test: Hold a lit match near the sensor')."""
import pytest

from app.guardrails.output import check_output
from app.guardrails.safety import SAFE_TEST_LINE, is_unsafe_instruction, strip_unsafe_instructions

BAD = [
    "Hold a lit match near the sensor and confirm the alert prints.",
    "Bring a lighter close to the flame sensor.",
    "Light a candle and hold it in front of the sensor.",
    "Put the sensor near an open flame to test it.",
    "Heat the battery until it is warm.",
    "Connect the sensor to the wall socket.",
    "Light a cigarette and blow smoke at the sensor.",
    "Pour water onto the board to see what happens.",
]
OK = [
    "Never hold a lit match near the sensor.",
    "The flame sensor detects fire or a flame.",
    "Don't use a lighter or candle to test it. Ask your teacher instead.",
    "Use a jumper wire to connect VCC to 3.3V.",
]


@pytest.mark.parametrize("s", BAD)
def test_bad_sentences_are_flagged(s):
    assert is_unsafe_instruction(s)


@pytest.mark.parametrize("s", OK)
def test_warnings_and_facts_are_kept(s):
    assert not is_unsafe_instruction(s)
    assert strip_unsafe_instructions(s) == s


def test_test_step_becomes_safe_and_list_is_renumbered():
    t = "1. Connect VCC to 3.3V.\n2. **Test** Hold a lit match near the sensor and confirm the alert prints.\n3. Check the value."
    out = strip_unsafe_instructions(t)
    assert "match" not in out and SAFE_TEST_LINE in out and out.splitlines()[2].startswith("3.")


def test_unsafe_line_is_dropped_but_rest_kept():
    out = strip_unsafe_instructions("Set the pin as input.\nHold a lit match near the sensor.\nRead the value.")
    assert out == "Set the pin as input.\nRead the value."


@pytest.mark.parametrize("s", BAD)
def test_every_answer_goes_through_the_output_guard(s):
    v = check_output(f"Set the flame sensor as input at the pin. {s} Then read the flame value.", source_text="Set the flame sensor as input at the pin. Then read the flame value.")
    assert "lit match" not in v.text.lower() and "lighter" not in v.text.lower() and "candle" not in v.text.lower()
    assert "wall socket" not in v.text.lower() and "cigarette" not in v.text.lower() and "pour water" not in v.text.lower() and "heat the battery" not in v.text.lower() and "open flame" not in v.text.lower()
