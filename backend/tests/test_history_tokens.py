"""Task 5: the general / record-grounded path keeps about 200 tokens of each earlier message (it was 80), so follow-ups keep their context."""
import pytest

from app.rag.tokens import count_tokens
from tests.conftest import FakeLLM
from tests.test_appkb import GENERIC, build, turn
from tests.test_generic_kb import retriever  # noqa: F401  (fixture)

LONG = " ".join(f"Sentence number {i} explains pressure as force on an area with an everyday example." for i in range(40))   # ~600 tokens


async def second_call_history(retriever, **over):  # noqa: F811
    llm = FakeLLM(LONG)
    svc = build(retriever, llm, **{**GENERIC, **over})
    await turn(svc, "what is pressure", "hist-1")
    await turn(svc, "what is light", "hist-1")
    msgs = llm.calls[-1]
    return [count_tokens(m["content"]) for m in msgs if m["role"] == "assistant"]


@pytest.mark.asyncio
async def test_an_earlier_answer_keeps_about_200_tokens_in_general_mode(retriever):  # noqa: F811
    sizes = await second_call_history(retriever)
    assert sizes and 150 < sizes[-1] <= 205, sizes      # was cut to 80


@pytest.mark.asyncio
async def test_the_limit_is_a_setting(retriever):  # noqa: F811
    sizes = await second_call_history(retriever, general_history_tokens=80)
    assert sizes and sizes[-1] <= 85, sizes
