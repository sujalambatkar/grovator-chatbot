"""Task 6: the reported questions and the alcohol conversation, checking the ROUTE (template or model) and the CONTENT the model is given."""
import pytest

from app.llm.prompts import ANSWER_SYSTEM, GENERAL_SYSTEM
from tests.conftest import FakeLLM
from tests.test_appkb import GENERIC, build, turn
from tests.test_generic_kb import retriever  # noqa: F401  (fixture)


async def say(svc, llm, msg, sid):
    """(route, model user content or None, answer)"""
    before = len(llm.calls)
    d = await turn(svc, msg, sid)
    if len(llm.calls) > before:
        return "LLM", llm.calls[-1][-1]["content"], d
    return f"TEMPLATE:{d.get('canned')}", None, d


@pytest.mark.asyncio
@pytest.mark.parametrize("msg,record", [
    ("i only asked about alcohol sensor didnt ask for the connections", "Alcohol Sensor"),
    ("is it important to connect the raindrop sensor to the something", "Raindrop Sensor"),
    ("can i use the alcohol sensor to detect fire", "Alcohol Sensor"),
    ("can i use the raindrop sensor underwater", "Raindrop Sensor"),
])
async def test_reported_questions_go_to_the_model_with_the_right_sensor_record(retriever, msg, record):  # noqa: F811
    llm = FakeLLM("It depends on the sensor.")
    r, ctx, d = await say(build(retriever, llm, **GENERIC), llm, msg, "t6-a")
    assert r == "LLM"
    assert f"SENSOR RECORD: {record}" in ctx and ctx.count("SENSOR RECORD") == 1
    assert d["answer"].startswith("It depends") and "Yes. The" not in d["answer"]


@pytest.mark.asyncio
async def test_how_do_i_write_code_after_the_alcohol_sensor_is_not_about_the_sensor(retriever):  # noqa: F811
    llm = FakeLLM("MODEL ANSWER")
    svc = build(retriever, llm, **GENERIC)
    r1, _, _ = await say(svc, llm, "what is the alcohol sensor", "t6-b")
    r2, ctx, d = await say(svc, llm, "how do i write code on this platform", "t6-b")
    # 27 Nov live run: the model invented editor steps here, so this is now an honest fixed reply (no model call), still not the sensor
    assert r1.startswith("TEMPLATE") and r2.startswith("TEMPLATE")
    assert "Alcohol" not in d["answer"] and "What it is" not in d["answer"] and "block" in d["answer"]   # since 30 Nov: Grovator's FAQ answer


@pytest.mark.asyncio
async def test_the_alcohol_conversation(retriever):  # noqa: F811
    llm = FakeLLM("MODEL ANSWER")
    svc = build(retriever, llm, **GENERIC)
    # 1. a bare sensor name: the model, with the sensor's record, under the "bare sensor name" instruction
    r1, ctx1, _ = await say(svc, llm, "Alcohol sensor", "t6-c")
    assert r1 == "LLM" and "SENSOR RECORD: Alcohol Sensor" in ctx1 and "bare sensor name" in llm.calls[-1][0]["content"]
    # 2. the substance, not the sensor: general knowledge, no sensor record
    r2, ctx2, _ = await say(svc, llm, "what is alcohol", "t6-c")
    assert r2 == "LLM" and llm.calls[-1][0]["content"] == GENERAL_SYSTEM and "SENSOR RECORD" not in ctx2
    # 3. "it" / "the sensor" go back to the sensor of the conversation, with the earlier turns as history
    r3, ctx3, _ = await say(svc, llm, "and whats the sensor used for it", "t6-c")
    assert r3 == "LLM" and "SENSOR RECORD: Alcohol Sensor" in ctx3 and llm.calls[-1][0]["content"].startswith(ANSWER_SYSTEM)
    history = " ".join(m["content"] for m in llm.calls[-1] if m["role"] == "user")
    assert "Alcohol sensor" in history and "what is alcohol" in history
