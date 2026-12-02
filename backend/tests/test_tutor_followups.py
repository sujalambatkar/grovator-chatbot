"""1 Dec screenshots: follow-ups that leave the knowledge base's fixed answers.
1. "how to create those projects step by step" -> "I don't have that information yet" + controller pins: now a build guide (parts, connections, blocks).
2. "ok lets just create earthquake or tremor detection application" -> only "1. Components needed": same build guide.
3. "you are not answering properly" -> an apology padded with a buzzer summary: now only "Sorry about that."
4. "which sensors out of these are used in measuring distance" (after the 59-sensor list) -> the list again; "which one measures distance
   out of them" -> "the only sensor in my kit records is the Pulse Oximeter": now the Ultrasonic Sensor, from the sensors' own descriptions.
5. "check your kit documentation" -> "Please ask your teacher."
"""
import pytest

from tests.conftest import FakeLLM
from tests.test_appkb import GENERIC, build, turn
from tests.test_generic_kb import retriever  # noqa: F401  (fixture)


def prompt(llm) -> str:
    return "\n".join(m["content"] for m in llm.calls[-1])


# ---- 1 / 2: build guide
@pytest.mark.asyncio
async def test_create_those_projects_step_by_step_gets_a_grounded_build_guide(retriever):  # noqa: F811
    from app.llm.prompts import BUILD_SYSTEM
    llm = FakeLLM("**Parts**\n- Vibration Sensor\n\n**Blocks**\n1. **Start**")
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, "what is the vibration sensor", "bld-1")
    await turn(svc, "how is it used in an applicaton also give exmample of where it can be used", "bld-1")
    await turn(svc, "yes and also let me know how to create those pprojects step by step", "bld-1")
    msgs = llm.calls[-1]
    assert msgs[0]["content"] == BUILD_SYSTEM
    p = prompt(llm)
    assert "PARTS:" in p and "Vibration Sensor" in p and "BLOCKS:" in p and "Set Vibration Sensor as input at Pin" in p and "If ... do" in p, p[-600:]
    assert "Grovator controller" not in p


@pytest.mark.asyncio
@pytest.mark.parametrize("q,parts", [("ok lets just create earthquake or tremor detectoin application", ["Vibration Sensor"]),
                                     ("how do I build a parking sensor", ["Ultrasonic Sensor", "Buzzer"]),
                                     ("how to make a fire alarm system", ["Flame Sensor", "Buzzer"])])
async def test_a_named_project_finds_its_sensors_from_their_descriptions(retriever, q, parts):  # noqa: F811
    llm = FakeLLM("**Parts**\n- x")
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, q, "bld-2" + q[:5])
    p = prompt(llm)
    for name in parts:
        assert f"- {name}" in p, (name, p[-500:])


@pytest.mark.asyncio
async def test_a_build_request_with_no_sensor_to_go_on_asks_which_sensors(retriever):  # noqa: F811
    llm = FakeLLM("unused")
    d = await turn(build(retriever, llm, **GENERIC), "how do I create this project step by step", "bld-3")
    assert llm.calls == [] and "Which sensors do you want to use" in d["answer"]


@pytest.mark.asyncio
async def test_a_build_guide_never_keeps_an_invented_block(retriever):  # noqa: F811
    from tests.test_live_findings import SeqLLM
    llm = SeqLLM(["**Blocks**\n1. **Start**\n2. **Read Earthquake Level** block\n3. **If ... do**",
                  "**Blocks**\n1. **Start**\n2. **Read Vibration sensor Data with Analog input Channel**\n3. **If ... do**"])
    d = await turn(build(retriever, llm, **GENERIC), "lets create an earthquake detection project", "bld-4")
    assert "Read Earthquake Level" not in d["answer"], d["answer"]


def test_a_one_item_numbered_list_loses_its_number():
    from app.guardrails.format import unnumber_single
    assert unnumber_single("Plan:\n\n1. **Components needed:**\n- Vibration Sensor") == "Plan:\n\n**Components needed:**\n- Vibration Sensor"
    assert unnumber_single("1. a\n2. b") == "1. a\n2. b"


# ---- 3: complaint
@pytest.mark.asyncio
@pytest.mark.parametrize("msg", ["you are not answering properly", "that's wrong", "not helpful"])   # "this is not what I asked" re-asks the earlier question instead (test_conversation_flow.py)
async def test_a_complaint_gets_only_an_apology(retriever, msg):  # noqa: F811
    llm = FakeLLM("unused")
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, "what is a buzzer", "cmp-1")
    n = len(llm.calls)
    d = await turn(svc, msg, "cmp-1")
    assert d["answer"] == "Sorry about that." and len(llm.calls) == n


@pytest.mark.parametrize("msg", ["is it wrong to connect vcc to 5v", "what is wrong with my buzzer", "the answer is wrong because the pin is 5"])
def test_a_question_with_the_word_wrong_is_not_a_complaint(msg):
    from app.chat.service import _COMPLAINT
    assert not _COMPLAINT.match(msg)


# ---- 4: which sensor does X
@pytest.mark.asyncio
@pytest.mark.parametrize("q", ["which sensors out of these are used in measuring distance", "which one measures distance out of them"])
async def test_which_of_these_measures_distance_after_the_sensor_list(retriever, q):  # noqa: F811
    llm = FakeLLM("unused")
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, "Which sensors can I connect?", "cap-1" + q[:6])
    d = await turn(svc, q, "cap-1" + q[:6])
    assert "Ultrasonic Sensor" in d["answer"] and "Pulse" not in d["answer"] and "59" not in d["answer"], d["answer"][:300]


@pytest.mark.asyncio
async def test_which_sensor_detects_gas_lists_every_gas_sensor(retriever):  # noqa: F811
    d = await turn(build(retriever, FakeLLM("unused"), **GENERIC), "which sensor detects gas", "cap-2")
    for name in ("Gas Sensor", "CO Sensor", "Air Quality"):
        assert name in d["answer"], d["answer"]


@pytest.mark.asyncio
async def test_a_capability_no_description_names_goes_to_the_model_with_the_parts_list(retriever):  # noqa: F811
    llm = FakeLLM("The LDR measures how bright it is.")
    await turn(build(retriever, llm, **GENERIC), "which sensor measures how bright the sun is", "cap-3")
    assert "KIT PARTS:" in prompt(llm) and "LDR" in prompt(llm)


@pytest.mark.asyncio
async def test_how_far_is_answered_from_the_descriptions(retriever):  # noqa: F811
    d = await turn(build(retriever, FakeLLM("unused"), **GENERIC), "which sensor measures how far something is", "cap-4")
    assert "Ultrasonic Sensor" in d["answer"], d["answer"]


def test_capability_does_not_take_pin_or_interface_questions():
    from knowledge.loader import load
    from app.chat.appkb import AppKB
    a = AppKB(load())
    assert a.capability("which pins are used for the relay") is None and a.capability("which sensors use I2C") is None


# ---- 5: ask your teacher, not the documentation
@pytest.mark.parametrize("text,want", [
    ("I don't have that detail yet. Please check your kit documentation or ask your teacher.", "I don't have that detail yet. Please ask your teacher."),
    ("Connect VCC to 5V. Check the datasheet for the exact voltage.", "Connect VCC to 5V. Please ask your teacher."),
    ("A buzzer makes sound.", "A buzzer makes sound."),
])
def test_documentation_pointers_become_ask_your_teacher(text, want):
    from app.guardrails.format import teacher_pointer
    assert teacher_pointer(text) == want


def test_fixed_replies_point_to_the_teacher_only():
    from app.chat.appkb import NOT_DOCUMENTED
    from app.llm.prompts import NO_INFO_REPLY, UNVERIFIED_PIN_REPLY
    for r in (NOT_DOCUMENTED, NO_INFO_REPLY, UNVERIFIED_PIN_REPLY):
        assert "teacher" in r and "documentation" not in r and "datasheet" not in r, r


# ---- "how do I create THESE projects": each idea's parts and blocks; then "build the second one": that idea's guide
IDEAS = ("1. **Automatic classroom lights:** A Motion sensor detects when people are in the room and switches on the lights via a Relay.\n"
         "2. **Energy use monitor:** A Power Meter measures electricity, and an LCD Display shows the live figure.\n"
         "3. **Smart fan control:** A DHT11 Climate sensor reads the room temperature and a DC Motor (fan) runs only when it is warm, with a Buzzer alert.")


@pytest.mark.asyncio
async def test_create_these_lists_each_ideas_parts_and_blocks(retriever):  # noqa: F811
    llm = FakeLLM(IDEAS)
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, "how can we save electricity in classrooms?", "each-1")
    n = len(llm.calls)
    d = await turn(svc, "how do I create these step by step", "each-1")
    a = d["answer"]
    assert len(llm.calls) == n, "0 tokens"
    assert "**1. Automatic classroom lights**" in a and "Motion Sensor" in a and "Set Relay as Output at Pin" in a
    assert "**3. Smart fan control**" in a and "DHT11 Climate Sensor" in a and "Turn On/Off Buzzer" in a
    assert "Tell me which one you want to build" in a


@pytest.mark.asyncio
@pytest.mark.parametrize("q,want,not_want", [("lets build the second one", "Power Meter", "DHT11"),
                                             ("how do I make the smart fan control project", "DHT11", "Power Meter")])
async def test_build_one_idea_from_the_list(retriever, q, want, not_want):  # noqa: F811
    llm = FakeLLM(IDEAS)
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, "how can we save electricity in classrooms?", "one-" + q[:5])
    await turn(svc, "how do I create these step by step", "one-" + q[:5])
    await turn(svc, q, "one-" + q[:5])
    p = prompt(llm)
    assert "PARTS:" in p and want in p and not_want not in p, p[-500:]


@pytest.mark.asyncio
async def test_a_build_guide_does_not_carry_the_chat_history(retriever):  # noqa: F811
    """Live 1 Dec: the earthquake guide first re-answered "what is it" and "how is it used" from the history, then was cut off."""
    llm = FakeLLM("**Parts**\n- Vibration Sensor")
    svc = build(retriever, llm, **GENERIC)
    await turn(svc, "what is the vibration sensor", "hist-1")
    await turn(svc, "where is it used", "hist-1")
    await turn(svc, "ok lets just create earthquake or tremor detectoin application", "hist-1")
    msgs = llm.calls[-1]
    assert len(msgs) == 2 and "where is it used" not in msgs[-1]["content"], [m["role"] for m in msgs]


def test_a_cut_off_empty_step_is_dropped_but_bold_block_steps_stay():
    from app.guardrails.format import drop_empty_tail
    assert drop_empty_tail("**Blocks**\n1. **Start**\n6. **Comparison (=)**\n7. **") == "**Blocks**\n1. **Start**\n6. **Comparison (=)**"


def test_a_build_guide_keeps_only_real_block_steps():
    """Live 1 Dec: the model wrote the prompt's order words as steps ("**set up**", "**repeat**", "**read**")."""
    from knowledge.loader import load
    from app.chat.appkb import AppKB
    out = AppKB(load()).keep_real_block_steps("**Blocks**\n1. **Start**: begin.\n2. **set up**: pins.\n3. **Get Motion Sensor Value**: read.\n"
                                              "4. **decide**: check.\n5. **If ... do**: act.", "motion sensor")
    assert "set up" not in out and "decide" not in out
    assert "1. **Start**" in out and "2. **Get Motion Sensor Value from Pin**" in out and "3. **If ... do**" in out, out
