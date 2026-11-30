"""Answers must answer the question asked (user screenshots, 27 Nov):
- "What voltage does the raindrop sensor need" got the sensor's description card, not the voltage.
- "how to connect alcohol sensor to the kit" said "DATA -> Available digital GPIO" and dataset jargon instead of plain steps."""
import pytest

from tests.conftest import FakeLLM
from tests.test_appkb import GENERIC, build, turn
from tests.test_generic_kb import retriever  # noqa: F401  (fixture)
from tests.test_template_gating import route


# ---- voltage questions get the voltage, from the records only ------------------------------------------------------------------
@pytest.mark.asyncio
@pytest.mark.parametrize("msg", ["What voltage does the raindrop sensor need", "what voltage does the alcohol sensor use",
                                 "how many volts does the raindrop sensor need", "what is the operating voltage of the alcohol sensor"])
async def test_voltage_question_answers_the_voltage_not_the_description(retriever, msg):  # noqa: F811
    llm = FakeLLM("MODEL ANSWER")
    r, d = await route(build(retriever, llm, **GENERIC), llm, msg, "volt-1")
    a = d["answer"]
    assert r == "TEMPLATE", a[:200]
    assert "What it is" not in a and "Detects" not in a, a[:200]           # not the description card
    assert "not documented" in a.lower() and "5V" in a, a                  # ESP32 kit: the dataset gives the connector's 5V, module voltage unknown
    assert "3.3V or 5V" in a and "Grovator controller" in a, a             # the controller row says it, labelled by kit
    assert "level shift" in a.lower(), a


@pytest.mark.asyncio
async def test_voltage_question_for_one_kit_shows_only_that_kit(retriever):  # noqa: F811
    llm = FakeLLM("MODEL ANSWER")
    _, d = await route(build(retriever, llm, **GENERIC), llm, "what voltage does the raindrop sensor need on the esp32 kit", "volt-2")
    assert "not documented" in d["answer"].lower() and "3.3V or 5V" not in d["answer"], d["answer"]


# ---- other attribute questions are never answered with the description card --------------------------------------------------
@pytest.mark.asyncio
@pytest.mark.parametrize("msg", ["what range does the ultrasonic sensor have", "what current does the buzzer draw", "what accuracy does the dht11 have"])
async def test_attribute_questions_never_get_the_description_card(retriever, msg):  # noqa: F811
    llm = FakeLLM("MODEL ANSWER")
    r, d = await route(build(retriever, llm, **GENERIC), llm, msg, "attr-1")
    assert "### What it is" not in d["answer"], (r, d["answer"][:200])


@pytest.mark.asyncio
@pytest.mark.parametrize("msg", ["what is the raindrop sensor", "tell me about the alcohol sensor", "what does the buzzer do"])
async def test_plain_what_is_still_gets_the_description(retriever, msg):  # noqa: F811
    llm = FakeLLM("MODEL ANSWER")
    r, d = await route(build(retriever, llm, **GENERIC), llm, msg, "attr-2")
    assert r == "TEMPLATE" and "What it is" in d["answer"], d["answer"][:200]


# ---- the connection answer is plain steps ---------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_connect_answer_is_plain_steps_a_student_can_follow(retriever):  # noqa: F811
    llm = FakeLLM("MODEL ANSWER")
    r, d = await route(build(retriever, llm, **GENERIC), llm, "how to connect alcohol sensor to the esp32 kit", "conn-1")
    a = d["answer"]
    assert r == "TEMPLATE"
    assert "→ Available digital GPIO" not in a, a                    # the raw dataset phrase is not an instruction
    assert "Signal" in a and "GND" in a and "GPIO5" in a, a           # where each wire goes, and which connectors are free to use
    assert "1." in a and "2." in a, a                                 # numbered steps
    assert "verify the module voltage" not in a, a                    # dataset jargon rewritten in plain words
    assert "voltage" in a.lower() and "level shift" in a.lower(), a   # ...but the voltage caution and level shifting stay
