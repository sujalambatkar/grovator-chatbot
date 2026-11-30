"""30 Nov screenshots.
1. Answers talked about the bot's own inputs: "The CONTEXT I have is cut off", "since the context I was given is empty", "in my notes".
   A student should read "I don't have that information yet" plus where to look, never how the prompt was built.
2. "alcohol" (one word, after a buzzer question) went to the router, which rewrote it into "the logic of distance + how do I connect the buzzer +
   alcohol": the answer was about buzzer wiring nobody asked for. A one-word sensor name is that sensor.
3. "what are kits" was sent to the model with an EMPTY context (the router's tokens left no room in the budget for the documents).
4. "what is the logic of calculate distance" got "I don't have the exact formula in my notes" instead of the explanation path.
5. "what is an ultrasonic sensor and what is an apple": the apple was answered. Each question is handled on its own; the apple is off-topic."""
import re

import pytest

from app.chat.splitter import split_questions
from app.guardrails.format import strip_meta
from app.llm.prompts import EXPLAIN_SYSTEM, OFF_TOPIC_REPLY
from tests.conftest import FakeLLM
from tests.test_appkb import GENERIC, build, turn
from tests.test_generic_kb import retriever  # noqa: F401  (fixture)


# 1 ------------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("raw,keep", [
    ("A kit is a set of parts. The CONTEXT I have is cut off, so I can't give you the full list of what's in each Grovator kit yet. "
     "For that, check the kit documentation or ask your teacher.", "A kit is a set of parts."),
    ("I don't have the specific details for the Grovator alcohol sensor yet, since the context I was given is empty.",
     "I don't have the specific details for the Grovator alcohol sensor yet."),
    ("I don't have the exact formula or code for this block in my notes. Check the example program.", "for this block. Check the example program."),
    ("The context doesn't list specific projects for this sensor, so I don't have that detail yet.", ""),
    ("I don't have the context documents for this question, so I can't give you the exact pins.", ""),
    ("Based on the information provided, the sensor measures distance.", "the sensor measures distance."),
])
def test_the_answer_never_talks_about_its_context_or_notes(raw, keep):
    out = strip_meta(raw)
    assert not re.search(r"\bcontext\b|\bnotes\b|\bcut off\b|\bprovided\b|\bI was given\b", out, re.I), out
    assert keep.lower() in out.lower(), out
    assert "I don't have" in out or "measures distance" in out, out


def test_ordinary_text_is_unchanged():
    for t in ["In this project, the LED turns on when it is dark.", "Write notes in your notebook.", "**Blocks:** If ... do"]:
        assert strip_meta(t) == t


@pytest.mark.asyncio
async def test_a_model_answer_is_cleaned_before_the_student_sees_it(retriever):  # noqa: F811
    llm = FakeLLM("Light is energy you can see. The context I have is cut off, so I can't say more.")
    d = await turn(build(retriever, llm, **GENERIC), "what is light", "p30-1")
    assert "context" not in d["answer"].lower() and "energy you can see" in d["answer"], d["answer"]


# 2 ------------------------------------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_a_one_word_sensor_name_is_that_sensor_not_a_rewrite_of_the_chat(retriever):  # noqa: F811
    llm = FakeLLM("The alcohol sensor detects alcohol vapour in the air.")
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, "how do I connect the buzzer", "p30-2")
    routers = len(llm.router_calls)
    await turn(svc, "alcohol", "p30-2")
    last = llm.calls[-1][-1]["content"]
    assert len(llm.router_calls) == routers, "no router rewrite for a sensor name"
    assert "SENSOR RECORD: Alcohol" in last and "Connection to the" not in last, last[:500]
    assert "buzzer" not in last.split("QUESTION:")[-1].lower()


# 3 ------------------------------------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_what_are_kits_is_answered_from_the_platform_sheet(retriever):  # noqa: F811
    llm = FakeLLM("MODEL")
    d = await turn(build(retriever, llm, **GENERIC), "what are kits", "p30-3")
    assert d.get("canned") == "faq" and "ESP32" in d["answer"] and d["tokens_total"] == 0, d["answer"]


@pytest.mark.asyncio
@pytest.mark.parametrize("q", ["what are the wiring rules of the gateway", "tell me about the controller ports", "what is grovator used for in schools"])
async def test_the_model_is_never_sent_an_empty_context(retriever, q):  # noqa: F811
    llm = FakeLLM("MODEL")
    await turn(build(retriever, llm, **GENERIC, token_estimate_factor=1.8), q, "p30-4")
    for call in llm.calls:
        assert not re.search(r"CONTEXT:\s*QUESTION:", call[-1]["content"]), call[-1]["content"][:300]


# 4 ------------------------------------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
@pytest.mark.parametrize("q", ["and what is the logic of calculate distance", "what is the logic behind calculate distance"])
async def test_the_logic_of_calculate_distance_gets_the_explanation(retriever, q):  # noqa: F811
    llm = FakeLLM("Distance = speed of sound x time / 2.")
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, "what is the ultrasonic sensor", "p30-5")
    await turn(svc, q, "p30-5")
    assert llm.calls[-1][0]["content"].startswith(EXPLAIN_SYSTEM[:60]), llm.calls[-1][0]["content"][:80]


# 5 ------------------------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("m,n", [
    ("what is an ultrasonic sensor and what is an apple", 2),
    ("how do I connect the buzzer and what pins does it use", 2),
    ("how do I connect the soil moisture sensor and the water pump", 1),
    ("what is the difference between a sensor and an actuator", 1),
])
def test_a_second_question_after_and_is_its_own_question(m, n):
    assert len(split_questions(m)[0]) == n, split_questions(m)


@pytest.mark.asyncio
async def test_an_off_topic_half_is_refused_and_the_rest_is_answered(retriever):  # noqa: F811
    def router(user):
        msg = user.split("MESSAGE: ", 1)[1]
        return {"intent": "off_topic" if "apple" in msg else "platform_faq", "query": msg}
    llm = FakeLLM("An apple is a round fruit.", router_fn=router)
    d = await turn(build(retriever, llm, **GENERIC), "what is an ultrasonic sensor and what is an apple", "p30-6")
    a = d["answer"]
    assert "Ultrasonic" in a and OFF_TOPIC_REPLY in a and "fruit" not in a, a
