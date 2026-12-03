"""3 Dec screenshot: "and now list all the blocks" got one ESP Camera block (the last topic) and "no all the blocks" got "I don't have a full list": the block sheet
(201 blocks, 9 categories) has them all. A request for ALL the blocks lists every block of the sheet, grouped as the editor palette, for 0 tokens."""
import pytest

from tests.conftest import FakeLLM
from tests.test_appkb import GENERIC, build, turn
from tests.test_generic_kb import retriever  # noqa: F401  (fixture)

ON = dict(enable_converse=True, **{**GENERIC, "history_turns": 6})


@pytest.mark.asyncio
@pytest.mark.parametrize("q", ["list all the blocks", "and now list all the blocks", "no all the blocks", "show me every block", "give me the full list of blocks",
                               "what are all the blocks", "list down all the blocks please", "i want to see all blocks", "all the blocks"])
async def test_a_request_for_all_the_blocks_lists_the_whole_sheet(retriever, q):  # noqa: F811
    llm = FakeLLM("unused")
    svc = build(retriever, llm, **ON)
    sid = "ab-" + str(abs(hash(q)) % 10**6)
    await turn(svc, "what sensors use the esp camera", sid)      # a previous topic must not hijack the list
    n = len(llm.calls)
    d = await turn(svc, q, sid)
    a = d["answer"]
    total = len(svc.appkb._sheet)
    assert a.startswith(f"Here are all {total} blocks"), a[:90]
    assert len(llm.calls) == n and d["tokens_total"] == 0
    missing = [b.title for b in svc.appkb._sheet if b.title not in a]
    assert not missing, missing[:5]
    for cat in svc.appkb._cats:
        assert f"**{cat}**" in a, cat
    assert "I don't have" not in a and "teacher" not in a.lower()


@pytest.mark.asyncio
@pytest.mark.parametrize("q,must,mustnot", [("list the blocks of the flame sensor", "Flame Sensor", "Here are all"), ("how many blocks are there", "201", "Here are all"),
                                            ("which blocks do i need for the buzzer", "Buzzer", "Here are all")])
async def test_specific_block_questions_still_get_their_own_answers(retriever, q, must, mustnot):  # noqa: F811
    llm = FakeLLM("A reply.")
    d = await turn(build(retriever, llm, **ON), q, "ab2-" + str(abs(hash(q)) % 10**6))
    assert must in d["answer"] and mustnot not in d["answer"]
