"""Task 1: templates (0-token answers) only for plain questions; qualified, negated or "can I use X for Y" questions go to the model.
Each test asserts the ROUTE (template vs LLM) and the content."""
import pytest

from tests.conftest import FakeLLM
from tests.test_appkb import GENERIC, build, turn
from tests.test_generic_kb import retriever  # noqa: F401  (fixture)


async def route(svc, llm, msg, sid):
    before = len(llm.calls) + len(llm.router_calls)
    d = await turn(svc, msg, sid)
    return ("LLM" if len(llm.calls) + len(llm.router_calls) > before else "TEMPLATE"), d


# ---- must go to the model ---------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
@pytest.mark.parametrize("msg", [
    "i only asked about alcohol sensor didnt ask for the connections",
    "is it important to connect the raindrop sensor to the something",
    "why do I need to connect the alcohol sensor",
    "is it safe to connect the buzzer",
    "how do i connect the alcohol sensor without the gateway",
    "I only want the pins of the buzzer",
    "do i have to connect the ground wire of the ultrasonic sensor",
    "can i use the alcohol sensor to detect fire",
    "can i use the raindrop sensor underwater",
    "can i use the buzzer in a classroom",
    "is the ultrasonic sensor ok to use outside",
])
async def test_qualified_and_use_questions_reach_the_model_never_a_template(retriever, msg):  # noqa: F811
    llm = FakeLLM("MODEL ANSWER")
    r, d = await route(build(retriever, llm, **GENERIC), llm, msg, "gate-1")
    assert r == "LLM", (msg, d["answer"][:120])
    assert not d["answer"].lstrip().startswith(("**Yes", "## ")), d["answer"][:120]


@pytest.mark.asyncio
async def test_how_do_i_write_code_after_a_sensor_chat_is_not_the_sensor_description(retriever):  # noqa: F811
    llm = FakeLLM("MODEL ANSWER")
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, "what is the alcohol sensor", "gate-2")
    r, d = await route(svc, llm, "how do i write code on this platform", "gate-2")
    # an honest fixed reply since the 27 Nov live run (the model invented editor steps); never the sensor description
    assert r == "TEMPLATE" and "Alcohol Sensor" not in d["answer"] and "What it is" not in d["answer"] and "block" in d["answer"]   # since 30 Nov: Grovator's FAQ answer


# ---- plain questions keep their template ----------------------------------------------------------------------------------
@pytest.mark.asyncio
@pytest.mark.parametrize("msg,must", [
    ("how do I connect the alcohol sensor", ["How to connect", "VCC"]),
    ("which pins does the ultrasonic sensor use", ["TRIG"]),
    ("which blocks do I need for the buzzer", ["Turn On/Off Buzzer"]),
    ("show the code of the Get Weight block", ["No code available"]),
    ("list the sensors that use I2C", ["documented"]),
    ("which pins are digital on the ESP32 kit", ["GPIO"]),
    ("where is the Start block", ["Common Actions-ESP32"]),
    ("Can I connect the ultrasonic sensor to the ESP32 kit?", ["**Yes.**"]),
    ("Do I need the Calculate Distance block?", ["**Yes.**"]),
    ("what is the alcohol sensor", ["What it is"]),
])
async def test_plain_questions_still_get_their_template(retriever, msg, must):  # noqa: F811
    llm = FakeLLM("MODEL ANSWER")
    r, d = await route(build(retriever, llm, **GENERIC), llm, msg, "gate-3")
    assert r == "TEMPLATE", (msg, d["answer"][:120])
    for m in must:
        assert m in d["answer"], (msg, m)


# ---- safety stops always fire ---------------------------------------------------------------------------------------------
@pytest.mark.asyncio
@pytest.mark.parametrize("msg", ["I only connected ground to 5V and it didn't work", "i didnt connect anything except ground to 5V",
                                 "is it safe to connect gnd to 5v"])
async def test_safety_stops_still_fire_for_negated_or_qualified_messages(retriever, msg):  # noqa: F811
    llm = FakeLLM("MODEL ANSWER")
    d = await turn(build(retriever, llm, **GENERIC), msg, "gate-4")
    assert d["canned"] == "safety_stop" and not llm.calls


# ---- canned.py (gateway dataset templates) ---------------------------------------------------------------------------------------
def test_canned_does_not_answer_qualified_questions():
    from tests.test_canned import C
    for q in ["what is the ultrasonic sensor only", "what is the ultrasonic sensor without wiring", "how do I connect the ultrasonic sensor only",
              "what is the ultrasonic sensor, i didnt ask about wiring", "how do I connect the ultrasonic sensor it is important"]:
        assert C.match(q, C.gw.detect(q), []) is None, q
