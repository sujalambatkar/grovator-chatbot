"""Student questions about the platform and block coding (knowledge/faq/*.yaml, from Grovator's two question sheets, 30 Nov).
- A question the sheet covers (every word of it is in one sheet question) gets that sheet answer from the file: 0 tokens.
- A looser wording goes to the model WITH the nearest sheet answers as notes, so the answer still comes from Grovator's content.
- A sensor-wiring or "what is the X sensor" question keeps its own template; an FAQ about another sensor is never used."""
import pytest

from app.chat.faq import FaqIndex
from knowledge.loader import load
from tests.conftest import FakeLLM
from tests.test_appkb import GENERIC, build, turn
from tests.test_generic_kb import retriever  # noqa: F401  (fixture)
from tests.test_template_gating import route

K = load()
IDX = FaqIndex(list(K.faq.values()))


def test_both_sheets_are_in_the_knowledge_base():
    tags = {e.tag for e in K.faq.values()}
    assert {"about", "account", "block_editor", "running_programs", "saving_sharing", "kits_setup", "help_support"} <= tags
    assert {"block_basics", "logic_conditions", "loops", "variables", "math", "text_output", "functions_timing",
            "mobile_bluetooth", "sensor_actuator_blocks", "program_logic", "debugging_logic"} <= tags
    assert len(K.faq) >= 200 and not K.problems


@pytest.mark.parametrize("e", list(K.faq.values()), ids=lambda e: e.id)
def test_every_sheet_question_finds_its_own_answer(e):
    m = IDX.match(e.q)
    assert m is not None and m.a == e.a, (e.q, m.id if m else None)


@pytest.mark.parametrize("q,expect", [
    ("how can I repeat something 5 times?", "loops-2"),
    ("What's a variable?", "variables-1"),
    ("how do i log out of grovator", "account-6"),
    ("I forgot my password. What should I do?", "account-3"),
    ("how do I save my project?", "saving_sharing-1"),
    ("how do i run my program", "running_programs-1"),
    ("what is grovator", "about-1"),
    ("how do I blink an LED", "sensor_actuator_blocks-1"),
    ("what is block coding", "block_basics-1"),
])
def test_a_close_wording_finds_the_sheet_answer(q, expect):
    m = IDX.match(q)
    assert m is not None and m.id == expect, (q, m.id if m else None)


@pytest.mark.parametrize("q", [
    "how do i read the value of a flame sensor",        # the sheet has the IR sensor only: never answer flame with IR blocks
    "how do I blink an LED on pin 5 twice a second",    # extra meaning: the model adapts the sheet answer
    "can i use it",
    "what is light",
    "how do i connect the ultrasonic sensor",
])
def test_a_question_the_sheet_does_not_fully_cover_is_not_answered_from_it(q):
    assert IDX.match(q) is None, (q, IDX.match(q).id)


@pytest.mark.asyncio
@pytest.mark.parametrize("q,needle", [
    ("how do I save my project?", "Save option"),
    ("how do i repeat something 5 times", "Repeat n times"),
    ("what is the difference between = and ≠", "'≠' checks"),
    ("can i download the slides", "cannot download"),
    ("how do I start a water pump when the soil is dry", "Turn On/Off Relay"),
])
async def test_a_sheet_question_is_answered_from_the_file_with_no_model_call(retriever, q, needle):  # noqa: F811
    llm = FakeLLM("MODEL ANSWER")
    r, d = await route(build(retriever, llm, **GENERIC), llm, q, "faq-1")
    assert r == "TEMPLATE" and needle in d["answer"] and d["tokens_total"] == 0, (q, d["answer"][:200])


@pytest.mark.asyncio
async def test_a_block_answer_lists_its_blocks(retriever):  # noqa: F811
    llm = FakeLLM("MODEL ANSWER")
    d = await turn(build(retriever, llm, **GENERIC), "how do i check if a value is between 20 and 30", "faq-2")
    assert "**Blocks:** Comparison (=), And / Or" in d["answer"], d["answer"]


@pytest.mark.asyncio
async def test_a_looser_wording_reaches_the_model_with_the_sheet_answer_as_notes(retriever):  # noqa: F811
    llm = FakeLLM("Use a loop with the LED blocks.")
    r, d = await route(build(retriever, llm, **GENERIC), llm, "how do I make my LED blink again and again forever", "faq-3")
    assert r == "LLM"
    prompt = "\n".join(m["content"] for m in llm.calls[-1])
    assert "GROVATOR FAQ" in prompt and "Set LED as Output at Pin" in prompt, prompt[-800:]


@pytest.mark.asyncio
async def test_notes_about_another_sensor_are_not_sent(retriever):  # noqa: F811
    llm = FakeLLM("MODEL ANSWER")
    await turn(build(retriever, llm, **GENERIC), "how do i read the value of a flame sensor", "faq-4")
    prompt = "\n".join(m["content"] for c in llm.calls for m in c)
    assert "Get IR Sensor Value" not in prompt, prompt[-800:]


@pytest.mark.asyncio
@pytest.mark.parametrize("q", ["what is the ultrasonic sensor", "how do I connect the ultrasonic sensor to the esp32 kit"])
async def test_sensor_templates_are_unchanged(retriever, q):  # noqa: F811
    llm = FakeLLM("MODEL ANSWER")
    r, d = await route(build(retriever, llm, **GENERIC), llm, q, "faq-5")
    assert r == "TEMPLATE" and d.get("canned") != "faq", (q, d["answer"][:120])


@pytest.mark.asyncio
@pytest.mark.parametrize("q", ["where is else block", "where is the else if block", "how do i add else if to my if block",
                               "how do i add an else part to my if block", "where do i find the else"])
async def test_else_and_else_if_are_in_the_if_blocks_settings_not_a_block_of_their_own(retriever, q):  # noqa: F811
    """30 Nov screenshot: "where is else block" went to the model, which looked for an "Else" block, then refused (3,101 tokens).
    Else / else if are added from the If ... do block's settings (gear), by dragging them in."""
    llm = FakeLLM("Find the Else block in Logic.")
    r, d = await route(build(retriever, llm, **GENERIC), llm, q, "faq-else")
    a = d["answer"]
    assert r == "TEMPLATE" and d["tokens_total"] == 0, (q, a)
    assert "If ... do" in a and "settings" in a and "drag" in a.lower() and "else if" in a, (q, a)
