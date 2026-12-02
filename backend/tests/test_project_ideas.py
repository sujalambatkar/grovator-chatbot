"""1 Dec 2026: "what can I build with a flame sensor, a buzzer and a servo?" must give project ideas from general knowledge, for ALL the
sensors named, and must not lose a good idea line because it says "connect". Pins / voltages / block names stay grounded in the files."""
import pytest

from tests.conftest import FakeLLM
from tests.test_appkb import GENERIC, build, turn
from tests.test_generic_kb import retriever  # noqa: F401  (fixture)

THREE = "I have a flame sensor, a buzzer and a servo motor, {q}"
WORDINGS = ["give examples of applicatoin for them", "what projects can I build with them?", "give me some ideas for them", "what can I make with these?",
            "what applications can I create using them?", "what can I do with them?"]


def prompt(llm) -> str:
    return "\n".join(m["content"] for m in llm.calls[-1])


@pytest.mark.asyncio
@pytest.mark.parametrize("q", WORDINGS)
async def test_an_ideas_question_gets_the_ideas_note_and_every_named_sensor(retriever, q):  # noqa: F811
    llm = FakeLLM("1. A fire alarm.\n2. A fire door.\n3. A warning light.")
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, THREE.format(q=q), "idea-1")
    p = prompt(llm)
    assert "IDEAS:" in p and "ONLY the sensors in the CONTEXT" in p, p[-600:]
    for name in ("SENSOR RECORD: Flame", "SENSOR RECORD: Buzzer", "SENSOR RECORD: Servo"):
        assert name in p, (name, p[:300])
    assert "do not say the record lacks ideas" in p.lower()


@pytest.mark.asyncio
async def test_ideas_prompt_fits_the_turn_budget_and_carries_no_wiring_rows(retriever):  # noqa: F811
    from app.rag.tokens import count_tokens
    llm = FakeLLM("1. A fire alarm.")
    svc = build(retriever, llm, **GENERIC, turn_token_budget=1000, token_estimate_factor=1.8)
    await turn(svc, THREE.format(q="what projects can I build with them?"), "idea-2")
    p = prompt(llm)
    assert count_tokens(p) * 1.8 + 120 <= 1000, count_tokens(p)   # the output is capped to what is left (at least 120), so the turn stays <= 1,000
    assert "Connection to the" not in p and "GPIO" not in p


@pytest.mark.asyncio
async def test_an_idea_that_says_connect_is_kept_but_a_pin_number_is_not(retriever):  # noqa: F811
    llm = FakeLLM("1. Fire alarm: connect the buzzer so it beeps when the flame sensor sees fire.\n2. Fire door: the servo closes a door, using GPIO21.")
    svc = build(retriever, llm, **GENERIC)
    d = await turn(svc, THREE.format(q="what projects can I build with them?"), "idea-3")
    assert "buzzer so it beeps" in d["answer"] and "GPIO21" not in d["answer"], d["answer"]


@pytest.mark.asyncio
async def test_a_plain_what_is_question_does_not_get_the_ideas_note(retriever):  # noqa: F811
    llm = FakeLLM("A flame sensor detects fire.")
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, "what is a flame sensor made of", "idea-4")
    assert "IDEAS:" not in prompt(llm)


@pytest.mark.asyncio
async def test_one_sensor_ideas_question_works_too(retriever):  # noqa: F811
    llm = FakeLLM("1. A rain alarm.")
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, "what projects can I build with a soil moisture sensor?", "idea-5")
    assert "IDEAS:" in prompt(llm) and "SENSOR RECORD: Soil Moisture" in prompt(llm)


@pytest.mark.asyncio
async def test_examples_of_one_sensors_applications_with_a_typo(retriever):  # noqa: F811
    """Screenshot 1 Dec: "give examples of ultra sonice sensor applicatoin" got "check your kit documentation or ask your teacher"."""
    llm = FakeLLM("1. Parking sensor.")
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, "give examples of ultra sonice sensor applicatoin", "idea-6")
    p = prompt(llm)
    assert "IDEAS:" in p and "SENSOR RECORD: Ultrasonic" in p, p[-500:]


def test_the_answer_prompt_allows_general_knowledge_but_not_kit_facts():
    from app.llm.prompts import ANSWER_SYSTEM
    assert "general knowledge" in ANSWER_SYSTEM and "never send the student elsewhere" in ANSWER_SYSTEM
    assert "ONLY from the CONTEXT" in ANSWER_SYSTEM


# ---- a real-world problem: the kit's parts list, short application ideas
@pytest.mark.asyncio
@pytest.mark.parametrize("q", ["agriculture consumes alot of water which is more than neccessary what to do?",
                               "how can we stop cars from hitting things while parking?",
                               "how can we save electricity in classrooms?"])
async def test_a_problem_statement_gets_the_kit_parts_list_and_the_ideas_prompt(retriever, q):  # noqa: F811
    from app.llm.prompts import IDEAS_SYSTEM
    from app.rag.tokens import count_tokens
    llm = FakeLLM("1. Smart irrigation: the soil moisture sensor tells the water pump when to run.")
    svc = build(retriever, llm, **GENERIC)
    d = await turn(svc, q, "prob-" + str(abs(hash(q)) % 10000))
    msgs = llm.calls[-1]
    assert msgs[0]["content"] == IDEAS_SYSTEM, msgs[0]["content"][:80]
    p = prompt(llm)
    for part in ("Soil Moisture", "Ultrasonic", "Motion", "Water Pump", "Relay"):
        assert part in p, part
    assert count_tokens(p) * 1.8 + 300 <= 1000, count_tokens(p)
    assert "GPIO" not in p and "Connection to the" not in p
    assert d["answer"].startswith("Smart irrigation")   # a one-item list loses its "1."


@pytest.mark.asyncio
async def test_a_plain_sensor_question_does_not_take_the_problem_path(retriever):  # noqa: F811
    from app.llm.prompts import IDEAS_SYSTEM
    llm = FakeLLM("It measures distance.")
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, "how do I connect the ultrasonic sensor to the esp32 kit", "prob-x")
    assert all(c[0]["content"] != IDEAS_SYSTEM for c in llm.calls)


# ---- the student insists: the previous question again, answered directly
@pytest.mark.parametrize("msg", ["no i want you to telll me", "pleaseeee", "just tell me", "you didnt answer my question", "plz tell me"])
def test_insisting_messages_are_recognised(msg):
    from app.chat.service import _INSIST
    assert _INSIST.match(msg), msg


@pytest.mark.parametrize("msg", ["tell me about the buzzer", "no", "ok", "please tell me how the servo works"])
def test_real_questions_are_not_insisting(msg):
    from app.chat.service import _INSIST
    assert not _INSIST.match(msg), msg


@pytest.mark.asyncio
async def test_insisting_asks_the_previous_question_again(retriever):  # noqa: F811
    llm = FakeLLM("1. Parking sensor.")
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, "what can I build with an ultrasonic sensor?", "ins-1")
    await turn(svc, "no i want you to tell me", "ins-1")
    p = prompt(llm)
    assert "QUESTION: what can I build with an ultrasonic sensor?" in p and "answer it directly" in p, p[-300:]
    assert "IDEAS:" in p and "SENSOR RECORD: Ultrasonic" in p


# ---- safety net: an answer that only says "look elsewhere" to a general-knowledge question is retried once
DEFLECT = ("For application examples, you could:\n- Check the ultrasonic sensor page in your Grovator kit documentation.\n"
           "- Ask your teacher for examples used in your class projects.\nI can also explain how the ultrasonic sensor works if that helps.")


def test_deflection_is_recognised_only_for_general_questions():
    from app.chat.service import is_deflection
    assert is_deflection("give examples of ultrasonic sensor applications", DEFLECT)
    assert not is_deflection("which pins does the ultrasonic sensor use", "I don't have that detail yet. Please check your kit documentation.")
    assert not is_deflection("give examples", "1. Parking sensor: it measures the distance to the wall and beeps when a car is too close. "
                                               "2. Water tank level: it measures how far the water is from the top. 3. A robot that avoids walls. "
                                               "Ask your teacher which one fits your class.")


@pytest.mark.asyncio
async def test_a_deflecting_answer_gets_one_direct_retry(retriever):  # noqa: F811
    from tests.test_live_findings import SeqLLM
    llm = SeqLLM([DEFLECT, "1. Parking sensor: beeps when a car is close.\n2. Tank level meter.\n3. A robot that avoids walls."])
    svc = build(retriever, llm, **GENERIC)
    d = await turn(svc, "give examples of ultrasonic sensor applications", "defl-1")
    assert len(llm.calls) == 2 and "Do not tell the student to look elsewhere" in llm.calls[1][-1]["content"]
    assert d["answer"].startswith("1. Parking sensor"), d["answer"]


@pytest.mark.asyncio
@pytest.mark.parametrize("q", ["how does it work", "how does the ultrasonic sensor work", "how it works"])
async def test_how_does_it_work_is_explained_not_the_what_is_card_again(retriever, q):  # noqa: F811
    """Screenshot 1 Dec: "how does it work" after "what is ultrasonic sensor" repeated the same "What it is" card."""
    llm = FakeLLM("It sends a sound pulse and times the echo.")
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, "what is ultrasonic sensor", "how-1" + q[:6])
    n = len(llm.calls)
    d = await turn(svc, q, "how-1" + q[:6])
    assert len(llm.calls) == n + 1 and "Ultrasonic" in prompt(llm), d["answer"][:120]
    assert "general knowledge" in prompt(llm)


@pytest.mark.asyncio
async def test_the_ideas_instruction_survives_the_token_budget_with_four_sensors(retriever):  # noqa: F811
    """Live 1 Dec: with 3 records the budget cut the note at the END of the prompt to "IDEAS:…" and the model gave 5 long ideas."""
    llm = FakeLLM("1. A fire alarm.")
    svc = build(retriever, llm, **GENERIC, turn_token_budget=1000, token_estimate_factor=1.8)
    await turn(svc, "what can I build with a flame sensor, buzzer, servo motor and an ultrasonic sensor?", "idea-7")
    p = prompt(llm)
    assert "give 3 short application ideas (or as many as the student asks for)" in p and "Do not say the record lacks ideas" in p, p[:400]
    for name in ("Flame", "Buzzer", "Servo", "Ultrasonic"):
        assert f"SENSOR RECORD: {name}" in p, name
