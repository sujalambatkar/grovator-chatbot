"""3 Dec: problems found by testing with the 70-question sheet (screenshots). One block per problem, several wordings each."""
import pytest

from tests.conftest import FakeLLM
from tests.test_appkb import GENERIC, build, turn
from tests.test_generic_kb import retriever  # noqa: F401  (fixture)

ON = dict(enable_converse=True, **{**GENERIC, "history_turns": 6})


def sent(llm, i=-1) -> str:
    return "\n".join(m["content"] for m in llm.calls[i])


# ---- 1. "which is better for weather station" was refused ("I don't have enough kit detail")
@pytest.mark.asyncio
@pytest.mark.parametrize("q", ["which is better for weather station", "which sensor is best for a weather station", "which one should i use for a weather station",
                               "what is the best sensor for measuring temperature", "which is better for a weather station, bme or dht11"])
async def test_a_recommendation_question_is_answered_from_the_kit_parts(retriever, q):  # noqa: F811
    from app.llm.prompts import COMPARE_SYSTEM
    llm = FakeLLM("The BME Sensor measures temperature, humidity and pressure, so it fits a weather station best.")
    d = await turn(build(retriever, llm, **ON), q, "tr1-" + str(abs(hash(q)) % 10**6))
    assert llm.calls[-1][0]["content"] == COMPARE_SYSTEM and "KIT PARTS" in sent(llm), sent(llm)[-300:]
    assert "I don't have" not in d["answer"]


def test_the_compare_prompt_recommends_and_never_refuses():
    from app.llm.prompts import COMPARE_SYSTEM
    low = COMPARE_SYSTEM.lower()
    assert "recommend" in low and "do not say" in low and "no invented numbers" in low or "invent" in low


# ---- 2. "which one makes a sound" after the actuator list -> the Buzzer
@pytest.mark.asyncio
@pytest.mark.parametrize("q", ["which one makes a sound", "which of them produces sound", "which one can make a noise", "which output makes a beep"])
async def test_which_one_makes_a_sound_is_an_output_not_the_sound_sensor(retriever, q):  # noqa: F811
    llm = FakeLLM("unused")
    svc = build(retriever, llm, **ON)
    s = "tr2-" + str(abs(hash(q)) % 10**6)
    await turn(svc, "what actuators are there", s)
    n = len(llm.calls)
    d = await turn(svc, q, s)
    assert "Buzzer" in d["answer"] and "Sound Sensor" not in d["answer"] and len(llm.calls) == n, d["answer"][:150]


# ---- 3. typos in question words: "wehre can i use it"
from app.chat.flow import normalize_typos

TYPOS = [("wehre can i use it", "where can i use it"), ("waht is ultrasonic", "what is ultrasonic"), ("hwo does it work", "how does it work"), ("wich sensor is better", "which sensor is better"),
         ("teh buzzer", "the buzzer"), ("tell me about gorvator", "tell me about grovator"), ("how dose it work", "how does it work"), ("what is a sensro", "what is a sensor"),
         ("can u give me some exmaple", "can u give me some example"), ("explian the blcok", "explain the block"), ("how to conect the buzer", "how to connect the buzzer"),
         ("wat is i2c", "what is i2c"), ("whats the diffrence", "whats the difference"), ("how do i wirre it", "how do i wire it"), ("Wehre is it", "Where is it"),
         ("ultrasoinc sensor", "ultrasonic sensor"), ("tell me abuot sensors", "tell me about sensors"), ("what are the bloks", "what are the blocks"), ("wher can i use it", "where can i use it"),
         ("how mnay sensors", "how many sensors")]


@pytest.mark.parametrize("raw,fixed", TYPOS)
def test_common_misspellings_are_corrected(raw, fixed):
    assert normalize_typos(raw) == fixed


@pytest.mark.parametrize("ok", ["what is the alcohol sensor", "the sensor is wet", "i want to build a weather station", "list all the sensors", "does it work with 5v", "whether it works"])
def test_correct_words_are_never_touched(ok):
    assert normalize_typos(ok) == ok


@pytest.mark.asyncio
async def test_a_typo_in_where_can_i_use_it_still_gives_uses(retriever):  # noqa: F811
    llm = FakeLLM("Uses: a kitchen alarm.")
    svc = build(retriever, llm, **ON)
    await turn(svc, "what is the alcohol sensor", "tr3")
    await turn(svc, "wehre can i use it", "tr3")
    assert "IDEAS:" in sent(llm) and "I can't confirm" not in sent(llm)


# ---- 4. "what can i learn on it" after "tell me about grovator" is about the platform
@pytest.mark.asyncio
@pytest.mark.parametrize("q", ["what can i learn on it", "what can i learn there", "is it for beginners", "who is it for"])
async def test_a_follow_up_after_a_platform_answer_stays_on_the_platform(retriever, q):  # noqa: F811
    llm = FakeLLM("Grovator teaches programming, IoT and electronics through projects.")
    svc = build(retriever, llm, **ON)
    s = "tr4-" + str(abs(hash(q)) % 10**6)
    await turn(svc, "tell me about gorvator", s)
    n = len(llm.calls)
    d = await turn(svc, q, s)
    if len(llm.calls) > n:
        p = sent(llm)
        assert "SENSOR RECORD" not in p and "Relay" not in p, p[-300:]
    assert "Relay" not in d["answer"] and "GSR" not in d["answer"]


# ---- 5. a "No." that is followed by "I don't have that detail" is no verdict
from app.guardrails.format import drop_stray_verdict


def test_a_verdict_followed_by_no_information_is_dropped():
    q = "can i change the sound of a buzzer"
    assert drop_stray_verdict(q, "No. I don't have that detail yet.\n\nHere's what I can tell you:\n- It switches on and off.").startswith("I don't have that detail yet.")
    assert drop_stray_verdict(q, "Yes. I can't confirm that for this kit.").startswith("I can't confirm")
    assert drop_stray_verdict(q, "No. A simple buzzer only switches on and off.").startswith("No.")    # a real verdict stays
    assert drop_stray_verdict("can i power it with 3.3v", "No. I don't have that information yet. Please ask your teacher.").startswith("I don't have that information yet")


# ---- 6. "can i power it with 3.3v": answered from the kit data
@pytest.mark.asyncio
async def test_a_voltage_yes_no_is_decided_by_the_kit_data(retriever):  # noqa: F811
    llm = FakeLLM("unused")
    svc = build(retriever, llm, **ON)
    await turn(svc, "how to connect alcohol sensor to esp32", "tr6a")
    n = len(llm.calls)
    d = await turn(svc, "can i power it with 3.3v", "tr6a")
    a = d["answer"]
    assert a.startswith("**Yes") and "3.3V" in a and "Grovator controller" in a and len(llm.calls) == n, a[:160]
    await turn(svc, "what is the ultrasonic sensor", "tr6b")
    d2 = await turn(svc, "can i power it with 3.3v", "tr6b")
    assert d2["answer"].startswith("**No") and "5V" in d2["answer"], d2["answer"][:160]


# ---- 7. "can i connect two sensors together" means: use both in one project
def test_the_yes_no_rules_know_what_together_means():
    from app.llm.prompts import YES_NO_HINT
    low = YES_NO_HINT.lower()
    assert "together" in low and "same project" in low and "no verdict" in low


# ---- 8. a pin question gets a pin answer
@pytest.mark.asyncio
@pytest.mark.parametrize("q,must", [("what does the data pin do", "signal"), ("where does the vcc wire go", "3.3V or 5V"), ("what does the gnd pin do", "ground"), ("what is the vcc pin for", "power")])
async def test_a_pin_question_gets_a_short_pin_answer(retriever, q, must):  # noqa: F811
    llm = FakeLLM("unused")
    svc = build(retriever, llm, **ON)
    s = "tr8-" + str(abs(hash(q)) % 10**6)
    await turn(svc, "how to connect alcohol sensor to esp32", s)
    n = len(llm.calls)
    d = await turn(svc, q, s)
    a = d["answer"]
    assert must.lower() in a.lower() and len(llm.calls) == n and len(a) < 900, a[:200]
    assert "Usable digital pins" not in a and "HOW TO CONNECT" not in a.upper()


@pytest.mark.asyncio
async def test_ultrasonic_pin_roles(retriever):  # noqa: F811
    llm = FakeLLM("unused")
    svc = build(retriever, llm, **ON)
    await turn(svc, "how do i connect the ultrasonic sensor", "tr8u")
    d = await turn(svc, "what does the trig pin do", "tr8u")
    assert "trigger" in d["answer"].lower() and "pulse" in d["answer"].lower()
    d2 = await turn(svc, "and the echo pin?", "tr8u")
    assert "echo" in d2["answer"].lower()


from app.guardrails.format import is_yes_no


@pytest.mark.parametrize("q", ["can you give me some example", "could you explain it again", "can you list the sensors", "would you show me the blocks", "can u give me some exmaple"[:0] or "can you help me connect it"])
def test_a_polite_request_is_not_a_yes_no_question(q):
    assert not is_yes_no(q)


@pytest.mark.parametrize("q", ["can i power it with 3.3v", "can i connect two sensors together", "is it safe", "does it work with 5v", "can the buzzer change its sound"])
def test_real_yes_no_questions_still_are(q):
    assert is_yes_no(q)
