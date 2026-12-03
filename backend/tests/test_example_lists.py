"""3 Dec screenshot: "can you give me some example" after an ultrasonic-sensor explanation -> "Sure! Here are 3 short project ideas:" and ONE idea; then "where are the other 2"
-> "I don't have that detail yet ... check how many ultrasonic sensors came with it". Fixes: examples after an explanation are IDEAS (several), a list never promises more than it
shows (one retry, else the number is corrected), and "where are the other 2" continues the list from the chat."""
import pytest

from tests.conftest import FakeLLM
from tests.test_appkb import GENERIC, build, turn
from tests.test_generic_kb import retriever  # noqa: F401  (fixture)
from tests.test_live_findings import SeqLLM

ON = dict(enable_converse=True, **{**GENERIC, "history_turns": 6})
CUT = "Sure! Here are 3 short project ideas using the ultrasonic sensor:\n\nParking Distance Alarm: The sensor measures how far a car is, and a buzzer sounds faster as it gets closer."
FULL = (CUT + "\n\nBin Level Checker: The sensor measures the distance to the rubbish inside a bin, so you know when it is nearly full."
        "\n\nDoor Opener: The sensor notices a person walking up to a door, and the kit opens or signals when they are close enough.")


def sent(llm, i=-1) -> str:
    return "\n".join(m["content"] for m in llm.calls[i])


from app.guardrails.format import fix_count_intro, list_promise


def test_the_promise_is_read_from_the_intro_and_the_items_from_bullets_numbers_or_titles():
    assert list_promise(CUT) == (3, 1)
    assert list_promise(FULL) == (3, 3)
    assert list_promise("Here are 3 ideas:\n1. **A**: x\n2. **B**: y") == (3, 2)
    assert list_promise("Great! Here are three examples:\n- a\n- b\n- c") == (3, 3)
    assert list_promise("A buzzer makes a sound.") == (0, 0)


def test_the_number_is_corrected_when_a_retry_cannot_fix_it():
    out = fix_count_intro(CUT)
    assert out.startswith("Sure! Here is 1 short project idea") or out.startswith("Sure! Here are 1 short project"), out[:70]
    assert fix_count_intro(FULL) == FULL


@pytest.mark.asyncio
@pytest.mark.parametrize("q,many", [("can you give me some example", True), ("give me some examples", True), ("more examples", True), ("give me an example", False), ("another example", False), ("give one example", False)])
async def test_some_examples_after_an_explanation_asks_for_three_and_an_example_for_one(retriever, q, many):  # noqa: F811
    llm = FakeLLM("The ultrasonic sensor measures distance using sound.")
    svc = build(retriever, llm, **ON)
    s = "ex-1-" + str(abs(hash(q)) % 10**6)
    await turn(svc, "what is the ultrasonic sensor", s)
    llm.reply = FULL
    await turn(svc, q, s)
    p = sent(llm)
    assert ("exactly 3 short, different examples" in p) is many and ("ONE new example" in p) is (not many), p[-500:]


@pytest.mark.asyncio
async def test_another_example_after_examples_is_still_one_more(retriever):  # noqa: F811
    llm = FakeLLM("The ultrasonic sensor measures distance using sound.")
    svc = build(retriever, llm, **ON)
    await turn(svc, "what is the ultrasonic sensor", "ex-2")
    llm.reply = FULL
    await turn(svc, "can you give me some example", "ex-2")
    llm.reply = "Water Level Monitor: the sensor measures the distance to the water."
    await turn(svc, "give me another example", "ex-2")
    assert "ONE new example" in sent(llm)


@pytest.mark.asyncio
async def test_a_list_that_promises_three_and_shows_one_is_retried_once(retriever):  # noqa: F811
    llm = SeqLLM([CUT, FULL])   # "what is the ultrasonic sensor" is a 0-token card
    svc = build(retriever, llm, **ON)
    await turn(svc, "what is the ultrasonic sensor", "ex-3")
    d = await turn(svc, "can you give me some examples", "ex-3")
    a = d["answer"]
    assert list_promise(a) == (3, 3), a
    assert "You promised 3" in sent(llm)             # the retry told the model what was missing


@pytest.mark.asyncio
@pytest.mark.parametrize("q", ["where are the other 2", "where are the rest", "what about the other ones", "show me the remaining ideas", "you said 3 where are the others"])
async def test_where_are_the_others_is_answered_from_the_chat(retriever, q):  # noqa: F811
    from app.llm.prompts import CONVERSE_SYSTEM
    llm = FakeLLM("x")
    svc = build(retriever, llm, **ON)
    await turn(svc, "give me examples of what to build with the ultrasonic sensor", "ex-4-" + str(abs(hash(q)) % 10**6))
    llm.reply = "Bin Level Checker: ...\n\nDoor Opener: ..."
    d = await turn(svc, q, "ex-4-" + str(abs(hash(q)) % 10**6))
    assert llm.calls[-1][0]["content"] == CONVERSE_SYSTEM and "I don't have that detail" not in d["answer"]


@pytest.mark.asyncio
async def test_the_followup_rewrite_never_runs_for_example_requests_or_the_other_two(retriever):  # noqa: F811
    llm = FakeLLM("The ultrasonic sensor measures distance using sound.")
    llm.resolve_fn = lambda u: "can you give me some example of how the ultrasonic sensor works"   # what the real model did on 3 Dec
    svc = build(retriever, llm, enable_resolve_llm=True, **ON)
    await turn(svc, "how does the ultrasonic sensor work", "ex-5")
    llm.reply = FULL
    await turn(svc, "can you give me some example", "ex-5")
    await turn(svc, "where are the other 2", "ex-5")
    assert llm.resolve_calls == []
