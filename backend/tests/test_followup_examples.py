"""User screenshot 27 Nov: after an ultrasonic explanation, "example" got the off-topic refusal and "give one example" got
"I don't have that detail yet" (2,853 tokens). Both are follow-ups: rework the PREVIOUS answer with an example."""
import pytest

from app.llm.prompts import REWRITE_SYSTEM
from tests.conftest import FakeLLM
from tests.test_appkb import GENERIC, build, turn
from tests.test_generic_kb import retriever  # noqa: F401  (fixture)


@pytest.mark.asyncio
@pytest.mark.parametrize("msg", ["example", "give one example", "an example please", "another example", "more examples",
                                 "give me a real life example", "any example?", "simple version", "one more example"])
async def test_short_example_follow_up_reworks_the_previous_answer(retriever, msg):  # noqa: F811
    llm = FakeLLM("Like a bat hearing its echo.")
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, "what is the ultrasonic sensor", "ex-fu")
    d = await turn(svc, msg, "ex-fu")
    assert d.get("refused_reason") is None, d["answer"]
    assert llm.calls and llm.calls[-1][0]["content"].startswith(REWRITE_SYSTEM), (msg, d["answer"][:120])
    assert "PREVIOUS ANSWER" in llm.calls[-1][-1]["content"] and "Ultrasonic" in llm.calls[-1][-1]["content"]


@pytest.mark.asyncio
@pytest.mark.parametrize("msg", ["examples of sensors", "give an example of an I2C sensor", "what is an example of a digital sensor"])
async def test_example_questions_with_their_own_topic_are_not_rewrites(retriever, msg):  # noqa: F811
    llm = FakeLLM("MODEL")
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, "what is the ultrasonic sensor", "ex-own")
    await turn(svc, msg, "ex-own")
    assert not any(c[0]["content"].startswith(REWRITE_SYSTEM) for c in llm.calls), msg


@pytest.mark.asyncio
async def test_example_follow_up_asks_for_one_new_example_not_the_whole_answer_again(retriever):  # noqa: F811
    llm = FakeLLM("A parking sensor beeps faster as the car gets closer.")
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, "what is the ultrasonic sensor", "ex-one")
    await turn(svc, "give one example", "ex-one")
    ask = llm.calls[-1][-1]["content"]
    assert "ONE new example" in ask and "do not repeat" in ask.lower(), ask[-300:]


@pytest.mark.asyncio
@pytest.mark.parametrize("msg", ["give one example for ultrasonic sensor usage", "what is the ultrasonic sensor used for",
                                 "real life uses of the ultrasonic sensor"])
async def test_usage_question_gets_the_record_without_wiring(retriever, msg):  # noqa: F811
    llm = FakeLLM("A parking sensor.")
    await turn(build(retriever, llm, **GENERIC), msg, "use-1")
    ctx = llm.calls[-1][-1]["content"]
    assert "Ultrasonic" in ctx and "GPIO" not in ctx and "VCC" not in ctx, ctx[:500]


@pytest.mark.asyncio
async def test_usage_plus_wiring_question_keeps_the_wiring(retriever):  # noqa: F811
    llm = FakeLLM("MODEL")
    await turn(build(retriever, llm, **GENERIC), "what is the ultrasonic sensor used for and why does it need two pins", "use-2")
    assert "TRIG" in llm.calls[-1][-1]["content"]


@pytest.mark.asyncio
async def test_usage_answer_has_no_invented_wiring(retriever):  # noqa: F811
    llm = FakeLLM("**Example: a parking sensor**\n\n1. **Wiring**\n   - Connect TRIG to ESP32 pin 5.\n   - Put an LED on pin 2.\n2. The car beeps faster as it gets closer to the wall.")
    d = await turn(build(retriever, llm, **GENERIC), "give one example for ultrasonic sensor usage", "use-3")
    assert "pin 5" not in d["answer"] and "pin 2" not in d["answer"] and "beeps faster" in d["answer"], d["answer"]
    note = llm.calls[-1][-1]["content"].lower()
    assert "no wiring" in note or "no pins, voltages, wiring steps" in note   # 1 Dec: an example question gets the ideas note, which also forbids wiring
