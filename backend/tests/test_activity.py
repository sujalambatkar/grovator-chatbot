"""Round 3 (3 Dec pasted chats, issues 4-10 in the plan): ONE record of what the chat is working on, replaced when the topic changes, filled from
what the bot actually said; intent by meaning (examples beat create); complete answers; no loops. Everything runs on the live knowledge base."""
import pytest

from tests.conftest import FakeLLM
from tests.test_appkb import GENERIC, build, turn
from tests.test_generic_kb import retriever  # noqa: F401  (fixture)
from app.memory.session import SessionState
from tests.test_hardware import STU

ON = dict(enable_converse=True, **{**GENERIC, "history_turns": 6})
PARTS = ("For a smart home, these parts would work well:\n\n1. **Motion**: detects people.\n2. **DHT11 Climate**: reads temperature.\n"
         "3. **LDR**: senses light.\n4. **Buzzer**: sounds an alert.\n\nWhich one would you like to start with?")
GUIDE = ("**Parts and wiring**\n- Ultrasonic Sensor\n\n**Blocks**\n1. **Start**: begin.\n2. **Set Ultrasonic Sensor as Echo Input at Pin and Trigger Output at Pin**: pins.\n"
         "3. **Get Distance with Echo and Trigger Pin**: read.\n4. **If ... do**: check.\n\n**Test** Move your hand towards the sensor.")


def sent(llm, i=-1) -> str:
    return "\n".join(m["content"] for m in llm.calls[i])


def system(llm, i=-1) -> str:
    return llm.calls[i][0]["content"]


async def state(svc, sid):
    return await svc.sessions.get(STU.user_id, sid)


# ---- issue 5: "examples" beats "create"
@pytest.mark.asyncio
@pytest.mark.parametrize("q", ["i want to create application using ultrasonic sensor give some examples", "lets build something with the flame sensor, show me some ideas",
                               "i want to make an app with the buzzer, any examples?"])
async def test_examples_win_over_create(retriever, q):  # noqa: F811
    from app.llm.prompts import BUILD_SYSTEM
    llm = FakeLLM("Here are 3 ideas:\n1. **A**: x\n2. **B**: y\n3. **C**: z")
    await turn(build(retriever, llm, **ON), q, "act-1")
    assert not llm.calls or system(llm) != BUILD_SYSTEM


# ---- issue 4: any noun after "lets build"
@pytest.mark.asyncio
@pytest.mark.parametrize("q,must", [("okay lets build parking helper", "Ultrasonic Sensor"), ("lets make a door alarm", "- Buzzer"), ("ok lets create a plant watering buddy", "")])
async def test_lets_build_any_noun_is_a_new_goal(retriever, q, must):  # noqa: F811
    from app.llm.prompts import BUILD_SYSTEM, PARTS_SYSTEM
    llm = FakeLLM(GUIDE)
    svc = build(retriever, llm, **ON)
    await turn(svc, "what is the servo motor", "act-2")      # an older sensor in the chat
    await turn(svc, q, "act-2")
    assert system(llm) in (BUILD_SYSTEM, PARTS_SYSTEM), system(llm)[:80]
    if must:
        assert must in sent(llm)
    if "parking" in q:
        assert "- Servo Motor (" not in sent(llm)   # a stale sensor never becomes the project


# ---- issue 7: a partial guide is still a guide
@pytest.mark.asyncio
async def test_a_partial_guide_is_saved_and_followed(retriever):  # noqa: F811
    llm = FakeLLM("**Parts and wiring**\n- Ultrasonic Sensor\n\n**Blocks**\n1. **Start**: begin.\n2. **Set Ultrasonic Sensor as Echo Input at Pin and Trigger Output at Pin**: pins.")
    svc = build(retriever, llm, **ON)
    await turn(svc, "lets do parking distance alarm project", "act-3")
    assert len((await state(svc, "act-3")).guide) == 2
    llm.reply = "ok"
    await turn(svc, "done", "act-3")
    await turn(svc, "done", "act-3")
    assert "step 1 of 2" in sent(llm, -2).lower() and "step 2 of 2" in sent(llm, -1).lower()


# ---- issue 9 / 10: a new parts list replaces the old guide; "step 1 of this application" builds a first mini-project from those parts
@pytest.mark.asyncio
async def test_a_new_topic_replaces_the_old_guide(retriever):  # noqa: F811
    from app.llm.prompts import BUILD_SYSTEM
    llm = FakeLLM(GUIDE)
    svc = build(retriever, llm, **ON)
    await turn(svc, "lets do parking distance alarm project", "act-4")
    assert (await state(svc, "act-4")).guide
    llm.reply = PARTS
    await turn(svc, "i have a problem statement, i want to create a smart home application how to do it", "act-4")
    st = await state(svc, "act-4")
    assert st.guide == [] and "smart home" in st.topic.lower()
    llm.reply = GUIDE
    await turn(svc, "okay whats the step 1 to create this application", "act-4")
    assert system(llm) == BUILD_SYSTEM and "- Motion" in sent(llm) and "- Ultrasonic Sensor (" not in sent(llm)   # a first mini-project from the parts the bot listed, not parking step 1


# ---- issue 8: the alarm has a buzzer; no invented numbers
@pytest.mark.asyncio
async def test_a_guide_for_an_alarm_includes_the_buzzer(retriever):  # noqa: F811
    llm = FakeLLM(GUIDE)
    svc = build(retriever, llm, **ON)
    await turn(svc, "can you give me examples of what i can build using ultrasonic sensor", "act-5")
    llm.reply = "Here are 3 ideas:\n1. **Parking distance alarm**: the ultrasonic sensor measures how far a car is.\n2. **Bin level checker**: x\n3. **Door opener**: y"
    await turn(svc, "ideas please", "act-5")
    llm.reply = GUIDE
    await turn(svc, "lets do parking distnace alarm project", "act-5")
    assert "- Buzzer" in sent(llm)


def test_the_build_rules_forbid_invented_numbers():
    from app.llm.prompts import BUILD_SYSTEM, CONVERSE_SYSTEM
    assert "invent" in BUILD_SYSTEM.lower() and "distance" in BUILD_SYSTEM.lower()
    assert "number" in CONVERSE_SYSTEM.lower()


# ---- issue 6: the intro never promises more than the list shows
from app.guardrails.format import fix_count_intro


def test_the_count_in_the_intro_matches_the_list():
    assert fix_count_intro("Here are 3 application ideas using the sensor:\n\n1. **A**: x\n2. **B**: y").startswith("Here are 2 application ideas")
    assert fix_count_intro("Here are 3 ideas:\n- a\n- b\n- c") == "Here are 3 ideas:\n- a\n- b\n- c"
    assert fix_count_intro("Here are three ideas:\n1. a\n2. b").startswith("Here are 2 ideas")
    assert fix_count_intro("A buzzer makes a sound.") == "A buzzer makes a sound."


# ---- issue 7: a deflection while a guide exists is replaced by the step itself; near-identical answers are caught
from app.chat.flow import deflects_from_guide, is_repeat_of


def test_a_deflection_with_a_guide_is_detected():
    assert deflects_from_guide("I don't have the next steps for this. The guide has the parts list for the Servo module.")
    assert deflects_from_guide("I don't have that detail yet. Please ask your teacher.")
    assert not deflects_from_guide("Now add the If block. I don't have that pin yet, ask your teacher.")


def test_a_near_identical_answer_is_a_repeat():
    a = "Great. Set the condition in your If ... do block so it checks whether the distance is less than your alarm distance. Tell me when that's done."
    assert is_repeat_of(a, a.replace("Great.", "Nice work."))
    assert not is_repeat_of(a, "Next, add the Print text block under the If block to show the result.")


# ---- structured, scannable output (3 Dec)
from app.guardrails.format import structure


def test_sections_get_their_own_line_and_steps_one_style():
    raw = "**Parts and wiring**\n- Ultrasonic Sensor\n**Blocks**\n1. **Start** - begins the program.\n2. **Set Pin** – sets the pin.\n**Test** Move your hand near the sensor."
    out = structure(raw)
    assert out == ("**Parts and wiring**\n- Ultrasonic Sensor\n\n**Blocks**\n1. **Start**: begins the program.\n2. **Set Pin**: sets the pin.\n\n**Test**\nMove your hand near the sensor.")
    assert structure(out) == out   # idempotent
    assert structure("A buzzer makes a sound.") == "A buzzer makes a sound."


@pytest.mark.asyncio
async def test_a_step_answer_carries_its_progress(retriever):  # noqa: F811
    llm = FakeLLM(GUIDE)
    svc = build(retriever, llm, **ON)
    await turn(svc, "lets do parking distance alarm project", "act-6")
    llm.reply = "**Step 1 of 5: Start**\n- Do: drag it in."
    d = await turn(svc, "what is the first step", "act-6")
    assert d["progress"] == {"step": 1, "of": 5}
    d2 = await turn(svc, "what is the flame sensor", "act-6")
    assert not d2.get("progress")


@pytest.mark.asyncio
async def test_an_answer_for_the_wrong_step_is_corrected(retriever):  # noqa: F811
    from tests.test_live_findings import SeqLLM
    llm = SeqLLM([GUIDE, "**Step 2 of 5: Set pins**\n- Do: skip ahead.", "**Step 1 of 5: Start**\n- Do: drag it in."])
    svc = build(retriever, llm, **ON)
    await turn(svc, "lets do parking distance alarm project", "act-7")
    d = await turn(svc, "yes done i have all these whats the next step", "act-7")
    assert d["answer"].startswith("**Step 1 of 5"), d["answer"]
    assert d["progress"] == {"step": 1, "of": 5}


@pytest.mark.asyncio
async def test_a_wrong_step_twice_falls_back_to_the_guides_own_step(retriever):  # noqa: F811
    from tests.test_live_findings import SeqLLM
    llm = SeqLLM([GUIDE, "**Step 3 of 5: x**\n- Do: y.", "**Step 4 of 5: x**\n- Do: y."])
    svc = build(retriever, llm, **ON)
    await turn(svc, "lets do parking distance alarm project", "act-8")
    d = await turn(svc, "done", "act-8")
    assert d["answer"].startswith("**Step 1 of 5: ") and "Say \"done\"" in d["answer"]


def test_a_followup_never_becomes_the_question_to_ask_again():
    from app.chat.resolve import note_answer, resolve
    st = SessionState()
    note_answer(st, "okay lets build parking helper", "guide")
    note_answer(st, "yes done i have all these whats the next step", "Step 1")
    assert st.question == "okay lets build parking helper"
    assert resolve("i didnt ask this", st).message.startswith("okay lets build parking helper")


# ---- 3 Dec screenshot: a friendly lead-in before the guide, and "**Test:** text" gets its own line
def test_a_label_with_the_colon_inside_the_bold_is_still_a_section():
    out = structure("**Blocks**\n1. **Start**: begin.\n**Test:** Move an object toward the sensor.")
    assert out.endswith("**Test**\nMove an object toward the sensor.")
    assert structure("**Parts and wiring:**\n- Buzzer") == "**Parts and wiring**\n- Buzzer"


@pytest.mark.asyncio
@pytest.mark.parametrize("q,names", [("okay lets build parking helper", "the Ultrasonic Sensor and the Buzzer"), ("i want to build a parking helper", "the Ultrasonic Sensor and the Buzzer")])
async def test_a_build_guide_starts_with_a_friendly_lead_in(retriever, q, names):  # noqa: F811
    llm = FakeLLM(GUIDE)
    d = await turn(build(retriever, llm, **ON), q, "act-9")
    first = d["answer"].split("\n")[0]
    assert first.startswith("Great idea! You can build this with ") and names in first and first.endswith("step by step:"), first
    assert "**Parts and wiring**" in d["answer"]
    st = await build_state(retriever, q)
    assert len(st.guide) >= 3   # the lead-in did not break the saved steps


async def build_state(retriever, q):  # noqa: F811
    llm = FakeLLM(GUIDE)
    svc = build(retriever, llm, **ON)
    await turn(svc, q, "act-10")
    return await svc.sessions.get(STU.user_id, "act-10")


# ---- 3 Dec screenshot: "explain with an example" after a fact answer got "Step 1 of 8" from a guide built earlier in the chat
@pytest.mark.asyncio
async def test_a_follow_up_about_a_fact_is_not_hijacked_by_an_old_guide(retriever):  # noqa: F811
    llm = FakeLLM(GUIDE)
    svc = build(retriever, llm, **ON)
    await turn(svc, "lets do parking distance alarm project", "act-11")
    llm.reply = "**Step 1 of 5: Start**\n- Do: drag it in."
    await turn(svc, "what is the first step", "act-11")
    llm.reply = "The ultrasonic sensor measures distance using sound."
    await turn(svc, "how exactly does the ultrasonic sensor work", "act-11")
    st = await state(svc, "act-11")
    assert st.on_steps is False and st.guide          # the guide is kept, but we are not on its steps right now
    llm.reply = "Imagine shouting at a wall and timing the echo."
    d = await turn(svc, "explain with an example", "act-11")
    p = sent(llm)
    assert "STEP NOTE: the student" not in p and not d.get("progress"), p[-500:]
    assert "measures distance using sound" in p        # it explains the PREVIOUS answer, from the chat


@pytest.mark.asyncio
async def test_done_next_still_resumes_the_guide_after_a_side_question(retriever):  # noqa: F811
    llm = FakeLLM(GUIDE)
    svc = build(retriever, llm, **ON)
    await turn(svc, "lets do parking distance alarm project", "act-12")
    llm.reply = "**Step 1 of 5: Start**\n- Do: drag it in."
    await turn(svc, "what is the first step", "act-12")
    llm.reply = "The ultrasonic sensor measures distance using sound."
    await turn(svc, "how exactly does the ultrasonic sensor work", "act-12")
    llm.reply = "**Step 2 of 5: Set pins**\n- Do: set the pins."
    d = await turn(svc, "ok done, next", "act-12")
    assert "STEP NOTE: the student is on step 2 of" in sent(llm) and d["progress"]["step"] == 2


@pytest.mark.asyncio
async def test_a_bare_ok_after_a_fact_is_not_a_step_but_after_a_step_it_is_still_a_chat_turn(retriever):  # noqa: F811
    llm = FakeLLM(GUIDE)
    svc = build(retriever, llm, **ON)
    await turn(svc, "lets do parking distance alarm project", "act-13")
    llm.reply = "The buzzer makes a sound when it gets power."
    await turn(svc, "what is the buzzer", "act-13")
    llm.reply = "Glad that helps."
    d = await turn(svc, "ok thanks that helps", "act-13")
    assert "STEP NOTE: the student" not in sent(llm) and not d.get("progress")
