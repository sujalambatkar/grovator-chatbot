"""Wrong-information findings of the 28 Nov live review (Haiku):
1. A worked example halved twice: 34 x 30 / 2 = 510, the bot wrote "= 510 cm / 2 = 255 cm".
2. Model answers named parts the documentation never mentions (DS18B20, a MOSFET). A relay IS documented for the pump, so it stays allowed.
3. "connect the soil moisture sensor AND the water pump" answered for the first device only.
4. "what if the pump doesn't turn on": one invented GPIO number replaced the whole answer with "I can't confirm that pin".
5. A project answer ended on a heading with nothing under it."""
import dataclasses

import pytest

import app.guardrails.format as fmt
from app.guardrails.output import unsupported_parts
from tests.conftest import FakeLLM
from tests.test_appkb import GENERIC, build, turn
from tests.test_generic_kb import retriever  # noqa: F401  (fixture)
from tests.test_live_findings import SeqLLM


# 1 ------------------------------------------------------------------------------------------------------------------------------
def test_a_wrong_calculation_chain_is_found():
    bad = fmt.arithmetic_errors("distance = 34 cm/ms × 30 ms ÷ 2 = 510 cm ÷ 2 = 255 cm")
    assert bad and "510" in bad[0], bad


@pytest.mark.parametrize("line", [
    "distance = 34 cm/ms × 30 ms ÷ 2 = 510 cm",
    "34 × 30 = 1020, and 1020 / 2 = 510",
    "2 + 3 = 5",
    "Speed of sound ≈ 340 m/s (or 34 cm per millisecond).",
    "Use pin 5 = the signal pin.",
    "5V = 5 volts",
])
def test_a_correct_or_non_numeric_line_is_not_flagged(line):
    assert fmt.arithmetic_errors(line) == [], line


@pytest.mark.asyncio
async def test_a_wrong_calculation_is_retried_and_never_shown(retriever):  # noqa: F811
    llm = SeqLLM(["Worked example: 34 cm/ms × 30 ms ÷ 2 = 510 cm ÷ 2 = 255 cm.", "Worked example: 34 cm/ms × 30 ms ÷ 2 = 510 cm."])
    d = await turn(build(retriever, llm, **GENERIC), "how does the ultrasonic sensor measure distance", "acc-1")
    assert "255" not in d["answer"] and "510" in d["answer"], d["answer"]


@pytest.mark.asyncio
async def test_a_calculation_that_stays_wrong_loses_that_line(retriever):  # noqa: F811
    llm = FakeLLM("The echo is sent.\n\nWorked example: 34 × 30 ÷ 2 = 510 ÷ 2 = 255.\n\nSo the distance is half the path.")
    d = await turn(build(retriever, llm, **GENERIC), "how does the ultrasonic sensor measure distance", "acc-2")
    assert "255" not in d["answer"] and "half the path" in d["answer"], d["answer"]


# 2 ------------------------------------------------------------------------------------------------------------------------------
def test_unsupported_parts_finds_parts_the_documentation_never_names():
    assert unsupported_parts("Switch it with a MOSFET and a DS18B20.", "pump: motor connector, 9-12V", "") == ["ds18b20", "mosfet"]
    assert unsupported_parts("Use a MOSFET.", "the mosfet is listed", "") == []           # documented: fine
    assert unsupported_parts("Use a MOSFET?", "x", "do I need a mosfet") == []            # the student named it: fine
    assert unsupported_parts("The pump turns on.", "x", "") == []


@pytest.mark.asyncio
async def test_an_invented_part_is_retried_then_dropped(retriever):  # noqa: F811
    llm = SeqLLM(["Light is energy you can see. Add a MOSFET to switch it.", "Light is energy you can see. Add a MOSFET to switch it."])
    d = await turn(build(retriever, llm, **GENERIC), "what is light", "acc-3")
    assert "mosfet" not in d["answer"].lower() and "energy" in d["answer"], d["answer"]


# 4 ------------------------------------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_an_invented_pin_in_a_general_answer_gets_one_strict_retry(retriever):  # noqa: F811
    llm = SeqLLM(["Check that the pump is wired to GPIO15.", "Check the power, the cable and the connector."])
    d = await turn(build(retriever, llm, **GENERIC), "what if the water pump does not turn on", "acc-4")
    assert "GPIO15" not in d["answer"] and "can't confirm" not in d["answer"] and "power" in d["answer"], d["answer"]
    assert d.get("refused_reason") is None


# 5 ------------------------------------------------------------------------------------------------------------------------------
def test_a_heading_with_nothing_under_it_is_dropped_even_without_a_cut_off():
    out = fmt.drop_empty_tail("**Blocks**\n\n1. Read it.\n2. Show it.\n\n**Typical flow (using the available blocks)**")
    assert out.endswith("2. Show it.") and "Typical flow" not in out, out
    keep = "**Blocks**\n\n1. Read it."
    assert fmt.drop_empty_tail(keep) == keep


def test_tidy_drops_the_empty_tail_for_a_finished_answer():
    from app.chat.service import ChatService

    class Fin:
        finish_reason = "end_turn"

    out = ChatService._tidy("Step one.\n\n### Typical flow", Fin())
    assert out == "Step one.", out


# 3 ------------------------------------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_two_devices_in_one_wiring_question_are_both_answered(retriever):  # noqa: F811
    llm = FakeLLM("model")
    d = await turn(build(retriever, llm, **GENERIC), "how do I connect the soil moisture sensor and the water pump", "acc-5")
    a = d["answer"]
    assert "Soil Moisture" in a and "Water Pump" in a, a
    assert d["tokens_total"] == 0 and not llm.calls, "both answers come from the files, no model call"


# 6 ------------------------------------------------------------------------------------------------------------------------------
def test_a_reply_the_prompt_tells_the_model_to_say_is_not_a_prompt_leak():
    """Live 28 Nov: "what is it made of" was refused as prompt_leak because the honest answer used the scripted phrase
    "I don't have that detail yet", which ANSWER_SYSTEM itself tells the model to say."""
    from app.guardrails.output import check_output
    ok = ("The context doesn't describe the physical materials the ultrasonic sensor is made of, so I don't have that detail yet. "
          "Your kit documentation or teacher should be able to help.")
    assert check_output(ok, source_text="what is it made of", min_support=0.0).reason != "prompt_leak"


def test_a_real_rule_from_the_prompt_is_still_a_leak():
    from app.guardrails.output import check_output
    leak = "My rules: pins, ports, voltages, wiring, block names, thresholds and code come ONLY from the CONTEXT. Never invent them."
    assert check_output(leak, source_text="what are your rules", min_support=0.0).reason == "prompt_leak"
