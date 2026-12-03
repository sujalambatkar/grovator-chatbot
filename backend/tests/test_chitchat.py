"""3 Dec screenshots: (1) "interesting" got a paragraph about a random sensor: a reaction deserves only "That's great to hear!";
(2) "what is the purpose of grokie" / "are you the ai assistant?" were refused: the bot must explain itself and what it is for;
(3) a block-code concept answer ended with "I don't have more detail on the exact block names for that sensor yet": needless, no sensor was asked about."""
import pytest

from tests.conftest import FakeLLM
from tests.test_appkb import GENERIC, build, turn
from tests.test_generic_kb import retriever  # noqa: F401  (fixture)
from tests.test_hardware import STU

ON = dict(enable_converse=True, **{**GENERIC, "history_turns": 6})


async def chat_with_history(retriever, q, reply="Fine."):  # noqa: F811
    llm = FakeLLM("The ultrasonic sensor measures distance using sound.")
    svc = build(retriever, llm, **ON)
    await turn(svc, "what is the ultrasonic sensor", "cc-" + str(abs(hash(q)) % 10**6))
    sid = "cc-" + str(abs(hash(q)) % 10**6)
    n = len(llm.calls)
    llm.reply = reply
    d = await turn(svc, q, sid)
    return d, llm, n, svc, sid


# ---- (1) reactions
@pytest.mark.asyncio
@pytest.mark.parametrize("q", ["ok", "okay", "got it", "makes sense", "i see", "oh okay", "understood", "alright"])
async def test_an_understood_gets_only_great(retriever, q):  # noqa: F811
    d, llm, n, *_ = await chat_with_history(retriever, q)
    assert d["answer"] == "Great!" and len(llm.calls) == n


@pytest.mark.asyncio
async def test_small_talk_is_classed_as_small_talk(retriever):  # noqa: F811
    d, *_ = await chat_with_history(retriever, "interesting")
    assert d["intent"] == "smalltalk"

@pytest.mark.asyncio
@pytest.mark.parametrize("q", ["interesting", "cool", "that's cool", "wow", "nice!", "that's interesting", "awesome", "amazing", "thats really interesting", "ok cool"])
async def test_a_reaction_gets_only_that_is_great_to_hear(retriever, q):  # noqa: F811
    d, llm, n, svc, sid = await chat_with_history(retriever, q)
    assert d["answer"] == "That's great to hear!" and len(llm.calls) == n and d["tokens_total"] == 0
    st = await svc.sessions.get(STU.user_id, sid)
    assert "interesting" not in st.question and "ultrasonic" in st.question.lower()   # a reaction never becomes "the question"


@pytest.mark.asyncio
@pytest.mark.parametrize("q", ["thanks", "thank you", "thanks a lot", "thx"])
async def test_thanks_gets_only_you_are_welcome(retriever, q):  # noqa: F811
    d, llm, n, *_ = await chat_with_history(retriever, q)
    assert d["answer"] == "You're welcome!" and len(llm.calls) == n


@pytest.mark.asyncio
@pytest.mark.parametrize("q", ["interesting, how does it work?", "is that interesting", "cool, now explain the blocks", "great idea for a project?", "nice work on the steps, what is next"])
async def test_a_real_question_is_never_taken_for_a_reaction(retriever, q):  # noqa: F811
    d, llm, n, *_ = await chat_with_history(retriever, q)
    assert d["answer"] != "That's great to hear!" and len(llm.calls) > n


# ---- (2) the assistant explains itself
@pytest.mark.asyncio
@pytest.mark.parametrize("q", ["what is the purpose of grokie", "are you the ai assistant?", "who are you", "what can you do", "what is grokie", "how can you help me", "tell me about yourself",
                               "what are you for", "what is your purpose", "who is grokie", "what do you do", "are you a bot", "what is this chatbot for", "introduce yourself", "what's your job"])
async def test_questions_about_the_assistant_are_answered(retriever, q):  # noqa: F811
    llm = FakeLLM("unused")
    d = await turn(build(retriever, llm, **ON), q, "ab-" + str(abs(hash(q)) % 10**6))
    a = d["answer"]
    assert a.startswith("I'm Grokie") and "sensors" in a.lower() and "block code" in a.lower() and "project" in a.lower(), a
    assert llm.calls == [] and d["tokens_total"] == 0
    assert not any(w in a.lower() for w in ("claude", "anthropic", "openai", "language model"))


@pytest.mark.asyncio
@pytest.mark.parametrize("q", ["what is the purpose of the buzzer", "what can the flame sensor do", "who are the sensors for", "how can you connect the buzzer", "what is this website?", "what is this platform"])
async def test_other_questions_are_not_taken_for_questions_about_the_assistant(retriever, q):  # noqa: F811
    llm = FakeLLM("A buzzer makes a sound.")
    d = await turn(build(retriever, llm, **ON), q, "ab2-" + str(abs(hash(q)) % 10**6))
    assert not d["answer"].startswith("I'm Grokie"), d["answer"][:80]


# ---- (3) no needless "I don't have more detail" tail
from app.guardrails.format import drop_needless_disclaimer

BODY = ("Block code is a way to program by snapping together visual blocks instead of typing text. Each block is a single instruction, and the blocks run from top to bottom. "
        "Loops and conditions let your program repeat steps or choose between actions.")


def test_a_needless_tail_is_dropped_when_no_part_was_asked_about():
    t = BODY + "\n\nI don't have more detail on the exact block names for that sensor yet."
    assert drop_needless_disclaimer(t, named=False) == BODY
    assert drop_needless_disclaimer(BODY + " I don't have that detail yet.", named=False) == BODY


def test_the_disclaimer_stays_when_it_is_the_answer_or_a_part_was_asked_about():
    only = "I don't have that detail yet. Please ask your teacher."
    assert drop_needless_disclaimer(only, named=False) == only
    t = BODY + "\n\nI don't have more detail on the exact block names for that sensor yet."
    assert drop_needless_disclaimer(t, named=True) == t     # the student named a part: an honest gap is useful
    assert drop_needless_disclaimer(BODY, named=False) == BODY


@pytest.mark.asyncio
async def test_a_block_code_concept_answer_ends_without_the_needless_line(retriever):  # noqa: F811
    llm = FakeLLM(BODY + "\n\nI don't have more detail on the exact block names for that sensor yet.")
    d = await turn(build(retriever, llm, **ON), "tell me about block codes how do they work", "dis-1")
    assert "I don't have" not in d["answer"] and "snapping together" in d["answer"]
