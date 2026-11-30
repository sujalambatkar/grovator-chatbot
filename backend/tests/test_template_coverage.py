"""A sensor template answers only questions it FULLY covers (28 Nov screenshot: "what is it used in" got the "What it is" card).

Root cause: the about / connect / voltage templates fired on a lead phrase ("what is", "connect", "voltage") and skipped only a short
deny-list of other words, so any wording missing from that list ("used in", "made of", "invented") got the wrong card. Now every word of
the question must belong to the template's own vocabulary, the sensor/kit names or filler; anything left over goes to the model."""
import pytest

from tests.conftest import FakeLLM
from tests.test_appkb import GENERIC, build, turn
from tests.test_generic_kb import retriever  # noqa: F401  (fixture)
from tests.test_template_gating import route


@pytest.mark.asyncio
@pytest.mark.parametrize("q", [
    "what is it used in",
    "where is it used",
    "what is it made of",
    "who invented it",
    "what is the history of it",
    "what is it called in hindi",
    "what is inside it",
    "what is the output of it",
    "what is the difference between it and an ir sensor",
])
async def test_a_follow_up_the_about_card_does_not_cover_goes_to_the_model(retriever, q):  # noqa: F811
    llm = FakeLLM("MODEL ANSWER")
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, "what is the ultrasonic sensor", "cov-1")
    r, d = await route(svc, llm, q, "cov-1")
    assert r != "TEMPLATE", (q, d["answer"][:120])


@pytest.mark.asyncio
@pytest.mark.parametrize("q", [
    "what is the ultrasonic sensor used in",
    "how do I connect the ultrasonic sensor to a battery",
    "what voltage does the raindrop sensor give out when wet",
])
async def test_a_named_sensor_question_with_extra_meaning_goes_to_the_model(retriever, q):  # noqa: F811
    llm = FakeLLM("MODEL ANSWER")
    r, d = await route(build(retriever, llm, **GENERIC), llm, q, "cov-2")
    assert r != "TEMPLATE", (q, d["answer"][:120])


@pytest.mark.asyncio
@pytest.mark.parametrize("q", [
    "what is the ultrasonic sensor",
    "what's an ultrasonic sensor?",
    "tell me about the ultrasonic sensor",
    "explain the ultrasonic sensor please",
    "how do I connect the ultrasonic sensor to the esp32 kit",
    "how to wire the ultrasonic sensor",
    "where do the pins of the ultrasonic sensor go",
    "what voltage does the raindrop sensor need",
    "which voltage is the raindrop sensor",
])
async def test_plain_questions_still_get_the_free_template(retriever, q):  # noqa: F811
    llm = FakeLLM("MODEL ANSWER")
    r, d = await route(build(retriever, llm, **GENERIC), llm, q, "cov-3")
    assert r == "TEMPLATE", (q, d["answer"][:120])
