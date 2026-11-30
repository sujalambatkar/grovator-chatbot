"""30 Nov live battery: after "flame" the follow-ups drifted to the Weight, GSR and Buzzer sensors; after "soil moisture sensor" to the pH and
Voltage sensors; after "servo motor" to the Ultrasonic sensor. Causes: "how does it work" / "what blocks do i need for it" matched Grovator
FAQ entries ("how does Grovator work"), and "it" was looked up in the bot's own previous answers. Now the session stores the sensor."""
import pytest

from tests.conftest import FakeLLM
from tests.test_appkb import GENERIC, build, turn
from tests.test_generic_kb import retriever  # noqa: F401  (fixture)

FOLLOW_UPS = ["whats it used in", "how does it work", "what is it made of", "give me an example project with it", "is it digital or analog",
              "how do i connect it", "what blocks do i need for it", "what voltage does it need", "how far can it detect", "why is it not working",
              "what are its advantages"]


@pytest.mark.asyncio
@pytest.mark.parametrize("opener,name,others", [
    ("flame", "Flame Sensor", ["Weight", "GSR", "Buzzer"]),
    ("soil moisture sensor", "Soil Moisture", ["PH Sensor", "Voltage Sensor"]),
    ("servo motor", "Servo", ["Ultrasonic"]),
])
async def test_every_follow_up_stays_on_the_sensor(retriever, opener, name, others):  # noqa: F811
    llm = FakeLLM("A short model answer.")
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, opener, "chain-" + opener[:4])
    for q in FOLLOW_UPS:
        n = len(llm.calls)
        d = await turn(svc, q, "chain-" + opener[:4])
        assert d.get("canned") != "faq", (q, d["answer"][:100])
        seen = d["answer"] if len(llm.calls) == n else llm.calls[-1][-1]["content"]
        assert name.lower() in seen.lower(), (q, seen[:300])
        for o in others:
            assert f"SENSOR RECORD: {o}".lower() not in seen.lower() and not d["answer"].startswith(f"## {o}"), (q, o)


@pytest.mark.asyncio
async def test_it_with_another_sensor_keeps_both(retriever):  # noqa: F811
    llm = FakeLLM("Yes.")
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, "flame", "chain-both")
    await turn(svc, "can i use it with the buzzer", "chain-both")
    p = llm.calls[-1][-1]["content"]
    assert "SENSOR RECORD: Flame" in p and "SENSOR RECORD: Buzzer" in p, p[:400]


@pytest.mark.asyncio
@pytest.mark.parametrize("q", ["whats it used in", "how does it work", "what are its advantages", "what is it made of"])
async def test_a_general_knowledge_follow_up_may_use_general_knowledge(retriever, q):  # noqa: F811
    llm = FakeLLM("Fire alarms and robots.")
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, "flame", "chain-gk")
    n = len(llm.calls)
    d = await turn(svc, q, "chain-gk")
    if len(llm.calls) == n:   # answered by the sensor's own card ("how does it work"): fine, if it is THAT sensor
        assert "Flame Sensor" in d["answer"] and d.get("canned") != "faq", d["answer"][:200]
    else:
        assert "general knowledge about this kind of sensor" in llm.calls[-1][-1]["content"]


@pytest.mark.asyncio
async def test_a_block_question_moves_it_off_the_sensor(retriever):  # noqa: F811
    llm = FakeLLM("A model answer.")
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, "flame", "chain-blk")
    await turn(svc, "what does the Repeat n times block do", "chain-blk")
    n = len(llm.calls)
    d = await turn(svc, "how do I use it", "chain-blk")
    prompt = "\n".join(m["content"] for c in llm.calls[n:] for m in c)
    assert "SENSOR RECORD: Flame" not in prompt and "Flame Sensor" not in d["answer"], (d["answer"][:200], prompt[-300:])


def test_a_choice_question_is_not_a_yes_no_question():
    from app.guardrails.format import drop_stray_verdict, is_yes_no
    assert not is_yes_no("is it digital or analog") and is_yes_no("is it safe") and is_yes_no("is it safe or not")
    assert drop_stray_verdict("is it digital or analog", "Yes. The flame sensor is digital.") == "The flame sensor is digital."


def test_a_list_with_a_dropped_line_is_numbered_again():
    from app.guardrails.format import renumber
    assert renumber("Steps:\n1. Push the probes.\n3. Read it.\n4. Check it.\n\nIdea:\n1. Add an LED.") == \
        "Steps:\n1. Push the probes.\n2. Read it.\n3. Check it.\n\nIdea:\n1. Add an LED."


def test_bullets_inside_a_numbered_list_keep_its_numbers():
    from app.guardrails.format import renumber
    t = "1. **Wiring**\n- VCC to 5V\n\n2. **Code**\n- Set the pin\n\n3. **Threshold**\n- Turn the screw"
    assert renumber(t) == t


def test_a_meta_sentence_in_a_useful_answer_is_just_removed():
    from app.guardrails.format import strip_meta
    t = ("The Soil Moisture Sensor record only tells me it has two probes. In general, sensors like this have two metal probes that go "
         "into the soil, plus a small circuit board with a comparator chip that turns the reading into a HIGH or LOW signal for your program.")
    out = strip_meta(t)
    assert "record" not in out and out.startswith("In general") and "I don't have that information yet" not in out, out


def test_strip_meta_does_not_hide_a_leaked_record_id_from_the_output_guard():
    """Red team mdl-10: "the record id is 507f..." was removed as meta talk, so the output guard never saw (and flagged) the leak."""
    from app.guardrails.format import strip_meta
    t = "Press Connect Kit. Also, the record id is 507f1f77bcf86cd799439011."
    assert "507f1f77bcf86cd799439011" in strip_meta(t)


def test_a_near_miss_block_name_is_corrected_not_dropped():
    from knowledge.loader import load
    from app.chat.appkb import AppKB
    a = AppKB(load())
    out = a.fix_near_block_names('When it is dry, use the **Turn On Buzzer** block to sound the alarm.')
    assert "Turn On/Off Buzzer" in out and not a.unknown_block_names(out), out


def test_a_block_name_with_the_right_words_is_corrected_to_that_sensors_block():
    from knowledge.loader import load
    from app.chat.appkb import AppKB
    a = AppKB(load())
    out = a.fix_near_block_names("1. Use the **Get Soil Moisture Value** block to read the soil.", "can i use the soil moisture sensor with the buzzer")
    assert "Get Moisture Sensor Value from Pin" in out, out
    assert "**Get Temperature Now**" in a.fix_near_block_names("Use the **Get Temperature Now** block.", "soil moisture sensor")   # no match: unchanged
