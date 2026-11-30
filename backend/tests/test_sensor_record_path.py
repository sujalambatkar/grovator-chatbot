"""Task 2b: a question about a named sensor that no template may answer goes to the model WITH that sensor's YAML record as its context
(not a keyword-retrieved page), keeps following the sensor across turns, and is checked for invented pins and voltages."""
import pytest

from app.llm.prompts import ANSWER_SYSTEM, UNVERIFIED_PIN_REPLY
from tests.conftest import FakeLLM
from tests.test_appkb import GENERIC, build, turn
from tests.test_generic_kb import retriever  # noqa: F401  (fixture)


@pytest.mark.asyncio
async def test_a_qualified_question_gets_the_sensor_record_as_its_context(retriever):  # noqa: F811
    llm = FakeLLM("A sensor needs its signal wire connected so the kit can read it.")
    d = await turn(build(retriever, llm, **GENERIC), "is it important to connect the raindrop sensor to the something", "rec-1")
    assert llm.calls and llm.calls[0][0]["content"].startswith(ANSWER_SYSTEM)   # (+ the yes/no hint: it is a yes/no question)
    ctx = llm.calls[0][-1]["content"]
    assert "SENSOR RECORD: Raindrop Sensor" in ctx and "Available digital GPIO" in ctx and "verify the module voltage" in ctx.lower()
    assert "Alcohol Sensor" not in ctx and "QUESTION: is it important" in ctx          # one record, no unrelated retrieved pages
    assert d["intent"] == "general_tech"


@pytest.mark.asyncio
async def test_the_follow_up_stays_on_the_sensor_of_the_conversation(retriever):  # noqa: F811
    llm = FakeLLM("Detecting alcohol vapour, for example in a breath-test demo.")
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, "Alcohol sensor", "rec-2")
    llm.calls.clear()
    await turn(svc, "and whats the sensor used for it", "rec-2")
    assert llm.calls and "SENSOR RECORD: Alcohol Sensor" in llm.calls[-1][-1]["content"]


@pytest.mark.asyncio
async def test_an_invented_pin_is_never_shown(retriever):  # noqa: F811
    llm = FakeLLM("Connect the signal wire to GPIO15.")
    d = await turn(build(retriever, llm, **GENERIC), "is it important to connect the raindrop sensor to a pin", "rec-3")
    assert "GPIO15" not in d["answer"] and d["answer"] == UNVERIFIED_PIN_REPLY


@pytest.mark.asyncio
async def test_a_documented_pin_is_allowed(retriever):  # noqa: F811
    llm = FakeLLM("It can use a digital pin such as GPIO5.")
    d = await turn(build(retriever, llm, **GENERIC), "is it important to connect the raindrop sensor to a pin", "rec-4")
    assert "GPIO5" in d["answer"]


@pytest.mark.asyncio
async def test_an_invented_voltage_is_never_shown(retriever):  # noqa: F811
    llm = FakeLLM("Power it with 12V and it will be fine.")
    d = await turn(build(retriever, llm, **GENERIC), "is it important to power the raindrop sensor correctly", "rec-5")
    assert "12V" not in d["answer"] and d["answer"] == UNVERIFIED_PIN_REPLY


@pytest.mark.asyncio
async def test_clarify_examples_come_from_the_sensor_records(retriever):  # noqa: F811
    d = await turn(build(retriever, FakeLLM("x"), **GENERIC), "how do I connect this", "rec-6")
    assert "Which sensor or module do you mean" in d["answer"] and "Alcohol Sensor" in d["answer"]
