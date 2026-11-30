"""Fewer input tokens per model answer without losing the session's context (28 Nov: model answers cost 1k-2.5k tokens, mostly input).
- The LAST turn is kept as before (question + ~200 tokens of the answer): follow-ups mostly refer to it.
- EARLIER turns keep the student's question and the first sentence of the answer (its gist), not 200 tokens of it.
- A rewrite request ("simplify it", "example") already carries the previous answer in its note: it is not sent twice."""
import pytest

from app.rag.tokens import count_tokens
from tests.conftest import FakeLLM
from tests.test_appkb import GENERIC, build, turn
from tests.test_generic_kb import retriever  # noqa: F401  (fixture)

QS = ["what is pressure", "what is light", "what is sound", "what is speed"]


def long_answer(topic: str) -> str:
    return f"{topic.title()} is the key idea here. " + " ".join(f"Detail {i} about {topic} with an everyday example for students." for i in range(40))


class TopicLLM(FakeLLM):
    """Answers each question with a long answer that names its topic, so the test can see which answers reach the prompt."""
    def _result(self, messages):
        q = messages[-1]["content"].rsplit("QUESTION:", 1)[-1].strip()
        self.reply = long_answer(q.split()[-1] if q else "topic")
        return super()._result(messages)


def prompt_tokens(msgs) -> int:
    return sum(count_tokens(m["content"]) for m in msgs)


@pytest.mark.asyncio
async def test_earlier_turns_are_compact_but_every_question_is_kept(retriever):  # noqa: F811
    llm = TopicLLM()
    svc = build(retriever, llm, **GENERIC, summary_mode="extractive")   # the live default: a free list of earlier questions
    for q in QS:
        await turn(svc, q, "cmp-1")
    d = await turn(svc, "what is energy", "cmp-1")
    msgs = llm.calls[-1]
    assert d["intent"] == "general_tech" and "CONTEXT:" not in msgs[-1]["content"], "test setup: every question must take the general path"
    text = "\n".join(m["content"] for m in msgs)
    for q in QS:
        assert q in text, f"earlier question lost: {q}"
    # tests keep HISTORY_TURNS=2: pressure / light have left the window and survive as questions in the session summary;
    # sound is still in the window and keeps the gist of its answer
    assert "Sound is the key idea here" in text, "gist of an earlier answer lost"
    assert "Detail 3 about speed" in text, "the last answer must keep its detail"
    assert "Detail 3 about pressure" not in text and "Detail 3 about light" not in text, "earlier answers must be compact"
    assert prompt_tokens(msgs) < 520, prompt_tokens(msgs)   # was ~1,250 with four 200-token answers


@pytest.mark.asyncio
async def test_a_rewrite_request_does_not_send_the_previous_answer_twice(retriever):  # noqa: F811
    llm = TopicLLM()
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, "what is pressure", "cmp-2")
    await turn(svc, "simplify it", "cmp-2")
    text = "\n".join(m["content"] for m in llm.calls[-1])
    assert text.count("Detail 3 about pressure") == 1, "previous answer sent twice"
    assert "what is pressure" in text


@pytest.mark.asyncio
async def test_a_follow_up_still_knows_the_sensor_from_earlier_turns(retriever):  # noqa: F811
    llm = FakeLLM("A model answer.")
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, "can I use the alcohol sensor to detect fire", "cmp-3")
    await turn(svc, "what is pressure", "cmp-3")
    await turn(svc, "what is light", "cmp-3")
    await turn(svc, "and what is it used for", "cmp-3")
    text = "\n".join(m["content"] for m in llm.calls[-1])
    assert "alcohol" in text.lower(), "the sensor discussed three turns ago must still reach the prompt"
