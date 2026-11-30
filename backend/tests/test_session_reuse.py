"""The same question asked again in the SAME chat session is answered from the earlier reply: 0 tokens, no model call.
(User, 27 Nov: "when asked the same question twice it consumes a lot of tokens".) Only model-written answers are remembered; anything
that depends on the last answer (simplify it, example) or on another sensor is NOT reused."""
import pytest

from app.memory.session import SessionState
from tests.conftest import FakeLLM
from tests.test_appkb import GENERIC, build, turn
from tests.test_generic_kb import retriever  # noqa: F401  (fixture)
from tests.test_live_findings import CutLLM


@pytest.mark.asyncio
async def test_same_question_twice_costs_no_tokens_the_second_time(retriever):  # noqa: F811
    llm = FakeLLM("Pressure is force on an area.")
    svc = build(retriever, llm, **GENERIC)
    d1 = await turn(svc, "what is pressure", "reuse-aaa1")
    n = len(llm.calls)
    assert n >= 1 and d1["tokens_total"] > 0
    d2 = await turn(svc, "what is pressure", "reuse-aaa1")
    assert len(llm.calls) == n, "the model was called again"
    assert d2["tokens_total"] == 0 and d2["input_tokens"] == 0 and d2["output_tokens"] == 0
    assert d2["answer"] == d1["answer"] and d2.get("cache_hit") == "session"


@pytest.mark.asyncio
@pytest.mark.parametrize("again", ["What is pressure?", "  what   is PRESSURE ", "what is pressure!!"])
async def test_case_spacing_and_punctuation_do_not_matter(retriever, again):  # noqa: F811
    llm = FakeLLM("Pressure is force on an area.")
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, "what is pressure", "reuse-aaa2")
    n = len(llm.calls)
    d = await turn(svc, again, "reuse-aaa2")
    assert len(llm.calls) == n and d["tokens_total"] == 0


@pytest.mark.asyncio
async def test_still_reused_after_many_other_questions(retriever):  # noqa: F811
    """The chat keeps only the last few turns; the remembered answers must outlive them."""
    llm = FakeLLM("A model answer.")
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, "what is pressure", "reuse-aaa3")
    for q in ["what is light", "what is sound", "what is temperature", "what is humidity", "what is gravity", "what is voltage"]:
        await turn(svc, q, "reuse-aaa3")
    n = len(llm.calls)
    d = await turn(svc, "what is pressure", "reuse-aaa3")
    assert len(llm.calls) == n and d["tokens_total"] == 0, "answer was forgotten after other turns"


@pytest.mark.asyncio
async def test_another_session_does_not_get_the_answer(retriever):  # noqa: F811
    llm = FakeLLM("A model answer.")
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, "what is pressure", "reuse-aaa4")
    n = len(llm.calls)
    d = await turn(svc, "what is pressure", "reuse-bbb4")
    assert len(llm.calls) > n and d["tokens_total"] > 0 and d.get("cache_hit") != "session"


@pytest.mark.asyncio
async def test_a_repeat_is_still_part_of_the_conversation(retriever):  # noqa: F811
    llm = FakeLLM("Pressure is force on an area.")
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, "what is pressure", "reuse-aaa5")
    await turn(svc, "what is pressure", "reuse-aaa5")
    st: SessionState = await svc.sessions.get(svc_user(), "reuse-aaa5")
    assert [t.user for t in st.turns].count("what is pressure") == 2


def svc_user():
    from tests.test_hardware import STU
    return STU.user_id


# ---- what must NOT be reused ------------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
@pytest.mark.parametrize("msg", ["simplify it", "example", "give one example"])
async def test_rewrite_requests_are_never_reused(retriever, msg):  # noqa: F811
    llm = FakeLLM("Like a bat hearing its echo.")
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, "what is the ultrasonic sensor", "reuse-aaa6")
    await turn(svc, msg, "reuse-aaa6")
    n = len(llm.calls)
    d = await turn(svc, msg, "reuse-aaa6")
    assert len(llm.calls) > n and d["tokens_total"] > 0, msg


@pytest.mark.asyncio
async def test_a_cut_off_answer_is_not_remembered(retriever):  # noqa: F811
    llm = CutLLM("Light is energy you can see.\n\n- It travels very fast.\n- It can bou")
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, "what is light", "reuse-aaa7")
    n = len(llm.calls)
    d = await turn(svc, "what is light", "reuse-aaa7")
    assert len(llm.calls) > n and d["tokens_total"] > 0


@pytest.mark.asyncio
async def test_a_sensor_follow_up_is_reused_only_for_the_same_sensor(retriever):  # noqa: F811
    llm = FakeLLM("A model answer.")
    svc = build(retriever, llm, **GENERIC)
    sid = "reuse-aaa8"
    await turn(svc, "can I use the alcohol sensor to detect fire", sid)
    await turn(svc, "and what is it used for", sid)          # about the alcohol sensor: answered by the model
    n = len(llm.calls)
    d = await turn(svc, "and what is it used for", sid)      # same sensor, same words: reused
    assert len(llm.calls) == n and d["tokens_total"] == 0
    await turn(svc, "can I use the ultrasonic sensor underwater", sid)
    n = len(llm.calls)
    d = await turn(svc, "and what is it used for", sid)      # "it" is now the ultrasonic sensor: NOT the alcohol answer
    assert len(llm.calls) > n and d["tokens_total"] > 0


@pytest.mark.asyncio
async def test_remembered_answers_are_capped(retriever):  # noqa: F811
    llm = FakeLLM("A model answer.")
    svc = build(retriever, llm, **GENERIC)
    for i in range(30):
        await turn(svc, f"what is the number {i} in science", "reuse-aaa9")
    st = await svc.sessions.get(svc_user(), "reuse-aaa9")
    assert 0 < len(st.answers) <= 20


@pytest.mark.asyncio
async def test_student_data_answers_are_never_remembered(retriever):  # noqa: F811
    """A my_data / tool answer holds a student's marks: it must not be copied into the session's answer memory."""
    from app.chat.service import ChatService
    ev_tool = {"tokens_total": 40, "answer": "Aarav scored 82%", "tool": "get_student_report", "intent": "my_data"}
    svc = build(retriever, FakeLLM("x"), **GENERIC)
    await ChatService._remember_answer(svc, svc_principal(), "reuse-aaa10", "aarav report", ev_tool)
    st = await svc.sessions.get(svc_user(), "reuse-aaa10")
    assert st.answers == {}


def svc_principal():
    from tests.test_hardware import STU
    return STU
