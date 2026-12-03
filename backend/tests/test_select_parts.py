"""3 Dec: the LLM chooses the kit parts for ANY problem statement (self-driving car, smart classroom, ...), from the whole parts list; the connections and block
names then come from the real kit data of what it chose. The old keyword list (parking -> ultrasonic ...) is only the fallback when the call fails."""
import json

import pytest

from tests.conftest import FakeLLM
from tests.test_appkb import GENERIC, build, turn
from tests.test_generic_kb import retriever  # noqa: F401  (fixture)
from tests.test_hardware import STU

ON = dict(enable_converse=True, enable_select_llm=True, **{**GENERIC, "history_turns": 6})
GUIDE = "**Parts and wiring**\n- x\n\n**Blocks**\n1. **Start**: begin.\n2. **Repeat while / until**: loop.\n3. **If ... do**: check.\n\n**Test**\nTry it."


def sent(llm, i=-1) -> str:
    return "\n".join(m["content"] for m in llm.calls[i])


def pick(*ids):
    return lambda user: {"ids": list(ids), "title": "project"}


@pytest.mark.asyncio
async def test_a_problem_the_keyword_list_never_saw_gets_the_models_parts(retriever):  # noqa: F811
    from app.llm.prompts import BUILD_SYSTEM
    llm = FakeLLM(GUIDE)
    llm.select_fn = pick("ultrasonic_sensor", "ir_sensor", "dc_motor")
    d = await turn(build(retriever, llm, **ON), "i want to create a self driving car, give me all the steps in one go", "sel-1")
    p = sent(llm)
    assert len(llm.select_calls) == 1 and llm.calls[-1][0]["content"] == BUILD_SYSTEM
    assert "- Ultrasonic Sensor" in p and "- IR Sensor" in p and "- DC Motor" in p and "- Buzzer" not in p     # exactly what the model chose, with the kit's own connections
    assert "Set DC Motor" in p or "DC Motor" in p.split("BLOCKS:")[-1]
    assert d["answer"].startswith("Here are all the steps")


@pytest.mark.asyncio
async def test_the_selector_sees_the_whole_parts_list_and_the_project(retriever):  # noqa: F811
    llm = FakeLLM(GUIDE)
    llm.select_fn = pick("motion_sensor", "lcd_display")
    await turn(build(retriever, llm, **ON), "lets build a smart classroom that counts students", "sel-2")
    u = llm.select_calls[0]
    assert "smart classroom that counts students" in u and "ultrasonic_sensor" in u and "dc_motor" in u and "lcd_display" in u   # ids the model can return
    assert u.count("\n") > 30


@pytest.mark.asyncio
async def test_do_the_same_with_a_new_project_replaces_the_old_parts(retriever):  # noqa: F811
    llm = FakeLLM(GUIDE)
    svc = build(retriever, llm, **ON)
    llm.select_fn = pick("ultrasonic_sensor", "buzzer")
    await turn(svc, "i want to create a smart parking system", "sel-3")
    llm.select_fn = pick("gps_sensor", "dc_motor", "servo_motor")
    await turn(svc, "i want to do the same with a self driving car", "sel-3")
    p = sent(llm)
    assert "- GPS Sensor" in p and "- DC Motor" in p and "- Servo Motor" in p and "- Buzzer" not in p
    assert "self driving car" in llm.select_calls[-1] and "smart parking system" in llm.select_calls[-1]   # it knows what "the same" refers to
    st = await svc.sessions.get(STU.user_id, "sel-3")
    assert set(st.activity_sensors) == {"gps_sensor", "dc_motor", "servo_motor"}   # the new project replaced the parking one


@pytest.mark.asyncio
@pytest.mark.parametrize("bad", [lambda u: {"ids": []}, lambda u: {"ids": ["not_a_sensor", "also_fake"]}, lambda u: {"oops": 1}])
async def test_a_failed_or_invalid_selection_falls_back_to_the_keyword_list(retriever, bad):  # noqa: F811
    llm = FakeLLM(GUIDE)
    llm.select_fn = bad
    await turn(build(retriever, llm, **ON), "okay lets build parking helper", "sel-4")
    assert "- Ultrasonic Sensor" in sent(llm)


@pytest.mark.asyncio
async def test_a_selection_error_never_breaks_the_answer(retriever):  # noqa: F811
    llm = FakeLLM(GUIDE)
    llm.select_error = RuntimeError("model down")
    d = await turn(build(retriever, llm, **ON), "okay lets build parking helper", "sel-5")
    assert "- Ultrasonic Sensor" in sent(llm) and d["answer"]


@pytest.mark.asyncio
async def test_the_selector_is_off_unless_enabled_and_never_runs_for_named_sensors(retriever):  # noqa: F811
    llm = FakeLLM(GUIDE)
    llm.select_fn = pick("buzzer")
    await turn(build(retriever, llm, **{**ON, "enable_select_llm": False}), "i want to create a self driving car", "sel-6")
    assert llm.select_calls == []
    llm2 = FakeLLM(GUIDE)
    llm2.select_fn = pick("buzzer")
    await turn(build(retriever, llm2, **ON), "lets build a project with the flame sensor and the buzzer", "sel-7")
    assert llm2.select_calls == []          # the student named the parts: nothing to choose


@pytest.mark.asyncio
async def test_the_chosen_parts_cost_one_small_call(retriever):  # noqa: F811
    from app.rag.tokens import count_tokens
    from app.llm.prompts import SELECT_SYSTEM
    assert count_tokens(SELECT_SYSTEM) <= 170
    llm = FakeLLM(GUIDE)
    llm.select_fn = pick("ultrasonic_sensor")
    d = await turn(build(retriever, llm, **ON), "i want to create a smart parking system", "sel-8")
    assert d["tokens_total"] > 0 and len(llm.select_calls) == 1


@pytest.mark.asyncio
async def test_what_has_it_got_to_do_with_the_car_is_answered_from_the_chat(retriever):  # noqa: F811
    from app.llm.prompts import CONVERSE_SYSTEM
    llm = FakeLLM(GUIDE)
    svc = build(retriever, llm, **ON)
    llm.select_fn = pick("ultrasonic_sensor", "dc_motor")
    await turn(svc, "i want to create a self driving car", "sel-9")
    llm.reply = "The ultrasonic sensor tells the car how far an obstacle is."
    await turn(svc, "waht has the ultrasonic sensor got to do with the car", "sel-9")
    assert llm.calls[-1][0]["content"] == CONVERSE_SYSTEM or "self driving car" in sent(llm)
    llm.reply = "It measures distance so the car can stop."
    await turn(svc, "what has it got to do with the car", "sel-9")
    assert llm.calls[-1][0]["content"] == CONVERSE_SYSTEM


@pytest.mark.asyncio
async def test_four_chosen_parts_all_reach_the_guide_notes_and_the_lead_in(retriever):  # noqa: F811
    llm = FakeLLM(GUIDE)
    llm.select_fn = pick("bme_sensor", "rainfall_sensor", "wind_speed_sensor", "lcd_display")
    d = await turn(build(retriever, llm, **ON), "i want to build a weather station for my school, give me all the steps in one go", "sel-10")
    p = sent(llm)
    for name in ("BME Sensor", "Rain Fall Sensor", "Wind Speed Sensor", "LCD Display"):
        assert f"- {name}" in p, name
        assert name in d["answer"].split("\n")[0], name
