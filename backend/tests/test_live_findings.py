"""Findings of the live student test run (27 Nov, groq gpt-oss-120b). Each test reproduces one wrong behaviour.
1. "how do I connect it to the esp32 kit" after the ultrasonic sensor: "it" was not resolved because a kit was named; the model invented GPIO23/22.
2. Answers cut off at the token limit ended mid-sentence ("- **Safety note** - Never connect").
3. Formulas came out as raw LaTeX ("\\frac{...}{2}"), unreadable for students.
4. The model named blocks that are not in the block sheet ("Water Pump block", "Read Temperature").
5. "how do I write code on this platform" got invented editor steps (AI1-AI4, a pH sensor nobody asked about).
6. "how does it measure distance" was not treated as a how-it-measures question.
7. A bare sensor name ("Alcohol sensor") still got wiring (VCC, GND, DO)."""
import dataclasses

import pytest

import app.guardrails.format as fmt
from tests.conftest import FakeLLM
from tests.test_appkb import GENERIC, build, turn
from tests.test_generic_kb import retriever  # noqa: F401  (fixture)
from tests.test_template_gating import route


class CutLLM(FakeLLM):
    def _result(self, messages):
        return dataclasses.replace(super()._result(messages), finish_reason="length")


class SeqLLM(FakeLLM):
    """Answers with the next scripted reply on every model call."""
    def __init__(self, replies):
        super().__init__(replies[0])
        self.replies = list(replies)

    def _result(self, messages):
        self.reply = self.replies[min(len(self.calls) - 1, len(self.replies) - 1)] if self.calls else self.replies[0]
        return super()._result(messages)


# 1 ------------------------------------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_it_with_a_kit_named_is_the_sensor_just_discussed(retriever):  # noqa: F811
    llm = FakeLLM("MODEL ANSWER GPIO23")
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, "what is the ultrasonic sensor", "fu-kit")
    r, d = await route(svc, llm, "how do I connect it to the esp32 kit", "fu-kit")
    assert r == "TEMPLATE", d["answer"][:200]
    assert "Ultrasonic" in d["answer"] and "GPIO23" not in d["answer"] and "**Grovator controller**" not in d["answer"], d["answer"]


# 2 ------------------------------------------------------------------------------------------------------------------------------
def test_trim_cut_off_drops_the_unfinished_tail():
    t = "- **Check power**\n  - The pump needs a supply.\n\n- **Safety note**\n  - Never connect"
    out = fmt.trim_cut_off(t)
    assert out.rstrip().endswith("The pump needs a supply.") and "Never connect" not in out and "Safety note" not in out, out


@pytest.mark.asyncio
async def test_cut_off_model_answer_is_trimmed_before_it_is_shown(retriever):  # noqa: F811
    llm = CutLLM("Light is energy you can see.\n\n- It travels very fast.\n- It can bou")
    _, d = await route(build(retriever, llm, **GENERIC), llm, "what is light", "cut-1")
    assert d["answer"].rstrip().endswith("It travels very fast."), d["answer"]


# 3 ------------------------------------------------------------------------------------------------------------------------------
def test_latex_becomes_plain_text():
    out = fmt.plain_math(r"{distance (cm)} = \frac{{echo time (µs)} \times 0.0343}{2} and \(v \approx 343\) \text{m/s}")
    assert "\\" not in out and "frac" not in out and "{" not in out, out
    assert "(2)" in out and "×" in out and "≈" in out, out


@pytest.mark.asyncio
async def test_latex_in_a_model_answer_is_shown_as_plain_text(retriever):  # noqa: F811
    llm = FakeLLM(r"Speed is distance over time: \frac{d}{t}.")
    _, d = await route(build(retriever, llm, **GENERIC), llm, "what is speed", "tex-1")
    assert "\\frac" not in d["answer"] and "(d) / (t)" in d["answer"], d["answer"]


# 4 ------------------------------------------------------------------------------------------------------------------------------
def test_unknown_block_names_are_found(retriever):  # noqa: F811
    kb = build(retriever, FakeLLM("x"), **GENERIC).appkb
    bad = kb.unknown_block_names("Use the **Water Pump** block, then the “Read Temperature” block and **Display Text in Row**. The Clear LCD Display block too.")
    assert "Water Pump" in bad and "Read Temperature" in bad, bad
    assert not any("Display Text" in b or "Clear LCD" in b for b in bad), bad


@pytest.mark.asyncio
async def test_invented_block_gets_a_strict_retry_with_the_real_names(retriever):  # noqa: F811
    llm = SeqLLM(["1. Add the **Show Heat Number** block.\n2. Add **Display Text in Row**.",
                  "1. Add **Get Temperature**.\n2. Add **Display Text in Row**."])
    _, d = await route(build(retriever, llm, **GENERIC), llm, "how do I show the temperature on the LCD", "blk-1")
    assert len(llm.calls) == 2, len(llm.calls)
    assert "Display Text in Row" in llm.calls[1][-1]["content"]            # the retry lists the real block names
    assert "Show Heat Number" not in d["answer"] and "Get Temperature" in d["answer"], d["answer"]


@pytest.mark.asyncio
async def test_a_near_miss_block_name_is_corrected_without_a_retry(retriever):  # noqa: F811
    """30 Nov: near misses ("Read Temperature" for "Get Temperature") were retried or their lines dropped; now they are corrected."""
    llm = SeqLLM(["1. Add the **Read Temperature** block.\n2. Add **Display Text in Row**.", "unused"])
    _, d = await route(build(retriever, llm, **GENERIC), llm, "how do I show the temperature on the LCD", "blk-3")
    assert len(llm.calls) == 1 and "Get Temperature" in d["answer"] and "Read Temperature" not in d["answer"], d["answer"]


@pytest.mark.asyncio
async def test_invented_block_that_survives_the_retry_is_removed(retriever):  # noqa: F811
    llm = FakeLLM("1. Add the **Read Temperature** block.\n2. Add **Display Text in Row**.")
    _, d = await route(build(retriever, llm, **GENERIC), llm, "how do I show the temperature on the LCD", "blk-2")
    assert "Read Temperature" not in d["answer"] and "Display Text in Row" in d["answer"], d["answer"]


# 5 ------------------------------------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
@pytest.mark.parametrize("msg", ["how do I write code on this platform", "how do i run my program", "how do I save my program in the editor"])
async def test_editor_how_to_is_honest_not_invented(retriever, msg):  # noqa: F811
    llm = FakeLLM("1. Open the ESP32 Block Editor app. 2. Use AI1-AI4.")
    r, d = await route(build(retriever, llm, **GENERIC), llm, msg, "code-1")
    a = d["answer"]
    assert r == "TEMPLATE" and "AI1" not in a, a
    # 30 Nov: Grovator's platform question sheet (knowledge/faq/platform.yaml) now answers these; before it, a fixed "not documented" reply
    assert d.get("canned") in ("faq", "editor_howto") and ("block" in a.lower() or "save" in a.lower() or "run" in a.lower()), a


# 6 ------------------------------------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_how_does_it_measure_uses_the_explain_mode(retriever):  # noqa: F811
    from app.llm.prompts import EXPLAIN_SYSTEM
    llm = FakeLLM("Sound goes out and comes back.")
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, "what is the ultrasonic sensor", "ex-1")
    await turn(svc, "how does it measure distance", "ex-1")
    assert llm.calls and llm.calls[-1][0]["content"].startswith(EXPLAIN_SYSTEM)


# 7 ------------------------------------------------------------------------------------------------------------------------------
@pytest.mark.asyncio
async def test_bare_sensor_name_gets_no_wiring_context(retriever):  # noqa: F811
    llm = FakeLLM("It senses alcohol vapour. What would you like to know?")
    await route(build(retriever, llm, **GENERIC), llm, "Alcohol sensor", "bare-1")
    ctx = llm.calls[-1][-1]["content"]
    assert "Alcohol" in ctx and "VCC" not in ctx and "GPIO" not in ctx, ctx[:400]


# ---- second live run ------------------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("t,must_end", [
    ("1. Send a pulse.\n2. Wait for the echo.\n3.", "Wait for the echo."),                       # an empty list item at the cut
    ("- Use the relay.\n- You cannot issue a separate “motor”", "Use the relay."),      # a closing quote is not the end of a sentence
])
def test_trim_cut_off_second_run(t, must_end):
    assert fmt.trim_cut_off(t).rstrip().endswith(must_end), fmt.trim_cut_off(t)


def test_block_names_inside_bold_and_after_e_g_are_checked(retriever):  # noqa: F811
    kb = build(retriever, FakeLLM("x"), **GENERIC).appkb
    bad = kb.unknown_block_names("3. **Water Pump block** – turn it on.\n1. Get the value from your sensor block (e.g., “Read Temperature”).")
    assert "Water Pump" in " ".join(bad) and "Read Temperature" in bad, bad


def test_the_pump_record_is_on_the_motor_interface_not_the_digital_pins(retriever):  # noqa: F811
    kb = build(retriever, FakeLLM("x"), **GENERIC).appkb
    rec = kb.sensor_record_text(["water_pump"], ["esp32_kit"])
    assert "(motor)" in rec and "GPIO5" not in rec, rec


def test_explain_prompt_asks_for_a_short_answer():
    from app.llm.prompts import EXPLAIN_SYSTEM
    import re
    assert re.search(r"under \d+ words", EXPLAIN_SYSTEM, re.I), EXPLAIN_SYSTEM


# ---- third live run -------------------------------------------------------------------------------------------------------------
def test_a_real_short_title_inside_an_invented_name_does_not_make_it_real(retriever):  # noqa: F811
    kb = build(retriever, FakeLLM("x"), **GENERIC).appkb
    assert kb.unknown_block_names("Convert it with a “Number → Text” block.") == ["Number → Text"]
    assert kb.unknown_block_names("Use the “Number” block and the **Calculate Distance** block.") == []


def test_trim_cut_off_drops_a_bold_heading_left_alone():
    t = "1. `Get Humidity` - obtain the humidity value.\n\n**Typical flow (using the available blocks)**\n\n"
    assert fmt.trim_cut_off(t).rstrip().endswith("obtain the humidity value."), fmt.trim_cut_off(t)


def test_block_name_after_an_arrow_is_checked(retriever):  # noqa: F811
    kb = build(retriever, FakeLLM("x"), **GENERIC).appkb
    assert kb.unknown_block_names("Get it from the DHT11 block → **Read Temperature**.") == ["Read Temperature"]
    assert kb.unknown_block_names("Use the DHT11 block → **Get Temperature**.") == []
