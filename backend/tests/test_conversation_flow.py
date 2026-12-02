"""2 Dec transcript (smart-home chat): the bot lost the thread. Scripted student chats; the fake model records what it was SENT, so these
check routing and context (what the model is given), not the wording of a live answer."""
import pytest

from tests.conftest import FakeLLM
from tests.test_appkb import GENERIC, build, turn
from tests.test_generic_kb import retriever  # noqa: F401  (fixture)


def sent(llm, i=-1) -> str:
    return "\n".join(m["content"] for m in llm.calls[i])


SMART = "okay lets solve this problem statement i want to create an smart home applicaton i want all the sensors required for it and steps to build it"


@pytest.mark.asyncio
async def test_problem_statement_after_the_catalog_is_not_a_build_guide_of_the_listed_sensors(retriever):  # noqa: F811
    from app.llm.prompts import PARTS_SYSTEM as IDEAS_SYSTEM
    llm = FakeLLM("- DHT11: temperature\n- LDR Module: light")
    svc = build(retriever, llm, **GENERIC)
    cat = await turn(svc, "list all the sensors", "cf-1")
    assert "Pulseoximeter" in cat["answer"]          # the catalog names them (the bot's own answer)
    await turn(svc, SMART, "cf-1")
    p = sent(llm)
    assert llm.calls[-1][0]["content"] == IDEAS_SYSTEM, p[-400:]
    assert "KIT PARTS" in p and "smart home" in p.lower()
    assert "Pulseoximeter Sensor V2.0 (UART): 3V3" not in p      # never the first sensors of the bot's own list


@pytest.mark.asyncio
async def test_a_reply_to_the_bots_options_keeps_the_topic(retriever):  # noqa: F811
    llm = FakeLLM("Could you tell me which part you'd like to start with?\n- Which sensors you need for your smart home app\n- What each sensor does\n- How they work together")
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, SMART, "cf-2")
    await turn(svc, "yes all those", "cf-2")
    p = sent(llm)
    assert "smart home" in p.lower(), p[-700:]
    assert "KIT PARTS" in p       # still the problem-statement route, not a list of every gateway device


@pytest.mark.asyncio
async def test_i_didnt_ask_this_asks_the_earlier_question_again(retriever):  # noqa: F811
    llm = FakeLLM("- DHT11: temperature")
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, SMART, "cf-3")
    n = len(llm.calls)
    await turn(svc, "i didnt ask this", "cf-3")
    assert len(llm.calls) == n + 1 and "smart home" in sent(llm).lower()


@pytest.mark.asyncio
async def test_an_answer_never_ends_on_a_bare_heading(retriever):  # noqa: F811
    llm = FakeLLM("It detects alcohol vapour.\n\nSimple project steps:")
    d = await turn(build(retriever, llm, **GENERIC), "how does the alcohol sensor work", "cf-4")
    assert not d["answer"].rstrip().endswith(":")


# ---- chat/resolve.py: the rules, without a model
from app.chat.resolve import is_conversational, note_answer, resolve
from app.memory.session import SessionState


def _st(question="i want a smart home app, which sensors?", answer="Which part first?\n- Which sensors you need\n- What each sensor does\n- How they work together"):
    st = SessionState()
    note_answer(st, question, answer)
    return st


def test_the_bots_open_question_and_its_options_are_remembered():
    st = _st()
    assert st.question.startswith("i want a smart home") and st.awaiting == ["Which sensors you need", "What each sensor does", "How they work together"]


@pytest.mark.parametrize("m", ["yes", "yes all those", "all of them", "ok sure", "yeah all", "go ahead", "Yes please!"])
def test_a_yes_after_an_offer_means_the_open_question(m):
    r = resolve(m, _st())
    assert r.kind == "confirm" and r.message.startswith("i want a smart home")


def test_an_ordinal_picks_that_option():
    assert "What each sensor does" in resolve("the second one", _st()).message
    assert "How they work together" in resolve("last one", _st()).message


@pytest.mark.parametrize("m", ["i didnt ask this", "i didn't ask that", "that's not what i asked", "no i did not ask for this"])
def test_not_what_i_asked_repeats_the_question(m):
    r = resolve(m, _st())
    assert r.kind == "reask" and r.message.startswith("i want a smart home") and "asking again" in r.message


@pytest.mark.parametrize("m", ["what is the ultrasonic sensor", "yes the buzzer", "all the sensors with I2C", "how do I wire it"])
def test_real_questions_are_left_alone(m):
    assert resolve(m, _st()).message == m


def test_a_yes_with_nothing_open_is_left_alone():
    st = SessionState()
    note_answer(st, "what is a buzzer", "A buzzer makes a sound.")
    assert st.awaiting == [] and resolve("yes", st).message == "yes"


def test_confirmations_never_overwrite_the_real_question():
    st = _st()
    note_answer(st, "yes all those", "Here they are.")
    assert st.question.startswith("i want a smart home") and is_conversational("yes all those")


# ---- the model step for short follow-ups
from app.llm.prompts import RESOLVE_SYSTEM
from app.rag.tokens import count_tokens


def test_the_resolve_prompt_is_small():
    assert count_tokens(RESOLVE_SYSTEM) <= 150


@pytest.mark.asyncio
async def test_a_short_follow_up_is_rewritten_with_the_chat_and_routed_as_that_question(retriever):  # noqa: F811
    llm = FakeLLM("fine")
    llm.resolve_fn = lambda u: "What does the soil moisture sensor do in the smart home project?"
    svc = build(retriever, llm, enable_resolve_llm=True, **GENERIC)
    await turn(svc, SMART, "cf-5")
    await turn(svc, "and the soil one?", "cf-5")
    assert len(llm.resolve_calls) == 1 and "CHAT TOPIC: " in llm.resolve_calls[0] and "smart home" in llm.resolve_calls[0] and "LAST MESSAGE: and the soil one?" in llm.resolve_calls[0]
    assert "QUESTION: What does the soil moisture sensor do" in sent(llm)


@pytest.mark.asyncio
async def test_first_questions_and_named_sensors_never_pay_for_the_resolve_call(retriever):  # noqa: F811
    llm = FakeLLM("fine")
    svc = build(retriever, llm, enable_resolve_llm=True, **GENERIC)
    await turn(svc, "what is a buzzer", "cf-6")
    await turn(svc, "what is the flame sensor", "cf-6")
    await turn(svc, "thanks", "cf-6")
    assert llm.resolve_calls == []


@pytest.mark.asyncio
async def test_a_failed_or_odd_rewrite_keeps_the_students_words(retriever):  # noqa: F811
    llm = FakeLLM("fine")
    llm.resolve_fn = lambda u: "x\ny"
    svc = build(retriever, llm, enable_resolve_llm=True, **GENERIC)
    await turn(svc, SMART, "cf-7")
    await turn(svc, "and the soil one?", "cf-7")
    assert "QUESTION: and the soil one?" in sent(llm)


@pytest.mark.asyncio
async def test_yes_all_those_after_an_ideas_list_goes_through_that_list_not_a_new_search(retriever):  # noqa: F811
    llm = FakeLLM("1. **Auto light**: Motion sensor and LED.\n2. **Fan**: DHT11 and DC Motor.\n3. **Alarm**: Gas sensor and Buzzer.")
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, "what can i build for a smart home", "cf-8")
    await turn(svc, "yes all those", "cf-8")
    assert "every item in your last answer" in sent(llm) and "Auto light" in sent(llm)


@pytest.mark.asyncio
async def test_asking_which_sensors_gets_the_parts_note(retriever):  # noqa: F811
    from app.llm.prompts import PARTS_SYSTEM
    llm = FakeLLM("- DHT11: temperature")
    await turn(build(retriever, llm, **GENERIC), "no i just want to know what type of sensors to use in the smart home", "cf-9")
    assert llm.calls[-1][0]["content"] == PARTS_SYSTEM


def test_the_options_before_a_closing_question_are_all_remembered_in_order():
    st = SessionState()
    note_answer(st, "which sensors for a smart home", "\n".join([f"{i}. **Part {i}**: does {i}." for i in range(1, 9)]) + "\n\nWhich one would you like to start with?")
    assert len(st.awaiting) == 8 and st.awaiting[0].startswith("Part 1")
    assert "Part 1" in resolve("yes the first one", st).message and "Part 3" in resolve("the third one", st).message


# ---- round 2: the model reads the chat for follow-ups about its own answers (chat/flow.py)
from app.chat.flow import numbered_steps, refers_to_answer, step_note
from app.guardrails.format import drop_empty_tail

GUIDE = "**Parts and wiring**\n- Alcohol Sensor\n\n**Blocks**\n1. **Start**: begin.\n2. **Set Alcohol Sensor as Input at Pin**: pin.\n3. **If ... do**: test.\n\n**Test** Ask your teacher to help you test it."


def test_numbered_steps_and_the_test_line():
    assert numbered_steps(GUIDE) == ["Start: begin.", "Set Alcohol Sensor as Input at Pin: pin.", "If ... do: test.", "Test: Ask your teacher to help you test it."]
    assert numbered_steps("1. a\n2. b") == []


def test_step_note_follows_the_student_through_the_guide():
    st = SessionState(guide=numbered_steps(GUIDE))
    assert "step 1 of 4" in step_note("what is the first step", st)
    assert "step 2 of 4" in step_note("done next", st) and st.step == 2
    assert "step 1 of 4" in step_note("go back to the previous step", st)
    assert "step 3 of 4" in step_note("explain step 3", st)
    assert "step 3 of 4" in step_note("i am stuck", st)   # no move: the current step
    st.step = 4
    assert "finished all 4" in step_note("done", st) and st.step == 4
    assert step_note("next", SessionState()) == ""


@pytest.mark.parametrize("m", ["what is the first step", "done next", "why", "explain that again", "ok", "what if it doesnt work", "and then?"])
def test_references_to_the_bots_own_answer_are_followups(m):
    assert refers_to_answer(m, SessionState(turns=[object()]), False)


@pytest.mark.parametrize("m,named", [("what is the flame sensor", True), ("thanks", False), ("how do i wire the buzzer", True)])
def test_named_things_and_smalltalk_are_not(m, named):
    assert not refers_to_answer(m, SessionState(turns=[object()]), named)
    assert not refers_to_answer("why", SessionState(), False)   # first message of a chat


def test_a_lone_stray_letter_is_not_left_at_the_end_of_an_answer():
    assert drop_empty_tail("Use a digital GPIO pin.\nl") == "Use a digital GPIO pin."


@pytest.mark.asyncio
async def test_repeat_is_the_same_answer_with_no_model_call(retriever):  # noqa: F811
    llm = FakeLLM("A buzzer makes a sound.")
    svc = build(retriever, llm, enable_converse=True, **GENERIC)
    first = await turn(svc, "why do we use pull-up resistors", "cf-r1")
    n = len(llm.calls)
    again = await turn(svc, "can you repeat please", "cf-r1")
    assert again["answer"] == first["answer"] and len(llm.calls) == n


@pytest.mark.asyncio
async def test_a_followup_sends_the_whole_recent_chat_and_the_step(retriever):  # noqa: F811
    from app.llm.prompts import CONVERSE_SYSTEM
    llm = FakeLLM(GUIDE)
    svc = build(retriever, llm, enable_converse=True, **{**GENERIC, "history_turns": 6})
    await turn(svc, "lets create alcohol free zone checker give me steps on how to build it", "cf-c1")
    llm.reply = "Step one."
    await turn(svc, "what is the first step", "cf-c1")
    assert llm.calls[-1][0]["content"] == CONVERSE_SYSTEM
    p = sent(llm)
    assert "STEP NOTE: the student is on step 1 of" in p and "**Start**" in p   # the guide itself is in the chat the model reads


@pytest.mark.asyncio
async def test_done_next_is_never_answered_with_the_old_answer(retriever):  # noqa: F811
    llm = FakeLLM(GUIDE)
    svc = build(retriever, llm, enable_converse=True, **{**GENERIC, "history_turns": 6})
    await turn(svc, "lets create alcohol free zone checker give me steps on how to build it", "cf-d1")
    llm.reply = "Step text."
    await turn(svc, "done next", "cf-d1")
    await turn(svc, "done next", "cf-d1")
    assert "step 1 of" in sent(llm, -2).lower() and "step 2 of" in sent(llm, -1).lower()
