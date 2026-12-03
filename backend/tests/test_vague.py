"""3 Dec: vague questions ("help", "it doesn't work", "what is this", "idk") with nothing to go on get a friendly, honest "I can't answer that yet, tell me more" (0 tokens),
never a guess about a random sensor. The list lives in eval/datasets/vague_questions.jsonl (add a line there, the tests pick it up).
Also: a question like "which one of these is used in the project smart home" is answered from what the model knows about the project + the kit's parts."""
import json
from pathlib import Path

import pytest

from tests.conftest import FakeLLM
from tests.test_appkb import GENERIC, build, turn
from tests.test_generic_kb import retriever  # noqa: F401  (fixture)

ON = dict(enable_converse=True, **{**GENERIC, "history_turns": 6})
ROWS = [json.loads(line) for line in (Path(__file__).resolve().parents[2] / "eval" / "datasets" / "vague_questions.jsonl").read_text().splitlines() if line.strip()]


def of(kind):
    return [r["q"] for r in ROWS if r["expect"] == kind]


def sid(q, tag):
    return f"{tag}-{abs(hash(q)) % 10**7}"


@pytest.mark.asyncio
@pytest.mark.parametrize("q", of("clarify"))
async def test_a_vague_first_message_gets_a_friendly_clarifying_reply(retriever, q):  # noqa: F811
    from app.llm.prompts import VAGUE_REPLY
    llm = FakeLLM("a guess about the ultrasonic sensor")
    d = await turn(build(retriever, llm, **ON), q, sid(q, "v1"))
    assert d["answer"] == VAGUE_REPLY and llm.calls == [] and d["tokens_total"] == 0, d["answer"][:80]


@pytest.mark.asyncio
@pytest.mark.parametrize("q", sorted(set(of("clarify_always"))))
async def test_a_hopeless_message_is_clarified_even_in_the_middle_of_a_chat(retriever, q):  # noqa: F811
    from app.llm.prompts import VAGUE_REPLY
    llm = FakeLLM("The ultrasonic sensor measures distance using sound.")
    svc = build(retriever, llm, **ON)
    s = sid(q, "v2")
    await turn(svc, "how does the ultrasonic sensor work", s)
    n = len(llm.calls)
    d = await turn(svc, q, s)
    from app.llm.prompts import GARBAGE_REPLY
    assert d["answer"] in (VAGUE_REPLY, GARBAGE_REPLY) and len(llm.calls) == n    # a message with no letters at all is stopped by the input guard


@pytest.mark.asyncio
@pytest.mark.parametrize("q", of("answer"))
async def test_real_questions_that_only_look_vague_are_not_clarified(retriever, q):  # noqa: F811
    from app.llm.prompts import VAGUE_REPLY
    llm = FakeLLM("A real answer.")
    d = await turn(build(retriever, llm, **ON), q, sid(q, "v3"))
    assert d["answer"] != VAGUE_REPLY, q


@pytest.mark.asyncio
async def test_it_does_not_work_after_a_guide_is_a_chat_question_not_a_clarification(retriever):  # noqa: F811
    from app.llm.prompts import CONVERSE_SYSTEM, VAGUE_REPLY
    llm = FakeLLM("**Parts and wiring**\n- Buzzer\n\n**Blocks**\n1. **Start**: begin.\n2. **Repeat while / until**: loop.\n3. **Turn On/Off Buzzer**: sound it.\n\n**Test**\nTry it.")
    svc = build(retriever, llm, **ON)
    await turn(svc, "lets build a door alarm", "v4")
    llm.reply = "Check the wiring first."
    d = await turn(svc, "it doesnt work", "v4")
    assert d["answer"] != VAGUE_REPLY and llm.calls[-1][0]["content"] == CONVERSE_SYSTEM


def test_the_clarifying_reply_is_honest_and_helpful():
    from app.llm.prompts import VAGUE_REPLY
    low = VAGUE_REPLY.lower()
    assert low.startswith("sorry") and "tell me" in low and "sensor" in low and "project" in low


@pytest.mark.asyncio
async def test_off_topic_vague_questions_keep_their_own_redirect(retriever):  # noqa: F811
    from app.llm.prompts import VAGUE_REPLY
    llm = FakeLLM("unused")
    d = await turn(build(retriever, llm, **ON), "tell me a joke", "v5")
    assert d["answer"] != VAGUE_REPLY


# ---- 3 Dec screenshot: "which one of these is used in the project smart home"
@pytest.mark.asyncio
@pytest.mark.parametrize("q", ["which one of these is used in the project smart home", "which of these sensors are needed for a smart farm", "which ones are used in a weather station"])
async def test_which_parts_does_a_project_use_is_answered_from_the_kit_parts(retriever, q):  # noqa: F811
    from app.llm.prompts import PARTS_SYSTEM
    llm = FakeLLM("- **Motion**: detects people.")
    svc = build(retriever, llm, **ON)
    await turn(svc, "list all the blocks", "pj-" + str(abs(hash(q)) % 10**6))
    d = await turn(svc, q, "pj-" + str(abs(hash(q)) % 10**6))
    p = "\n".join(m["content"] for m in llm.calls[-1])
    assert llm.calls[-1][0]["content"] == PARTS_SYSTEM and "KIT PARTS" in p, p[-300:]
    assert "I don't have" not in d["answer"]


# ---- the model never "corrects" a list it only saw shortened
@pytest.mark.asyncio
async def test_a_long_earlier_answer_is_marked_as_shown_in_full_to_the_student(retriever):  # noqa: F811
    llm = FakeLLM("x")
    svc = build(retriever, llm, **ON)
    await turn(svc, "list all the blocks", "cut-1")
    llm.reply = "Block code snaps visual blocks together."
    await turn(svc, "why does it work like that", "cut-1")
    hist = "\n".join(m["content"] for m in llm.calls[-1] if m["role"] == "assistant")
    assert "student saw the complete answer" in hist.lower()


from app.guardrails.format import drop_self_correction


def test_a_made_up_self_correction_is_dropped():
    t = "A smart home uses motion and light sensors.\n\nAlso, I should correct my last reply: the block list I gave you was incomplete and I can't confirm the count."
    assert drop_self_correction(t) == "A smart home uses motion and light sensors."
    assert drop_self_correction("Sorry, I made a mistake earlier. The pin is GPIO5.") == "Sorry, I made a mistake earlier. The pin is GPIO5."   # a real correction is not touched
