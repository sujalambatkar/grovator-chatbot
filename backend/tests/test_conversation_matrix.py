"""Round 3, plan W6: the conversation invariants over EVERY kit sensor, not the two I happened to try. FakeLLM + the live knowledge base; what is
checked is what the model is SENT and what the session remembers, so a sensor with no special rule still has to behave."""
import re

import pytest

from knowledge.loader import validate
from tests.conftest import FakeLLM
from tests.test_appkb import GENERIC, GENERIC_DIR, build, turn
from tests.test_generic_kb import retriever  # noqa: F401  (fixture)
from tests.test_hardware import STU

ON = dict(enable_converse=True, **{**GENERIC, "history_turns": 6})
K = validate(GENERIC_DIR)
SENSORS = sorted(sid for sid, sn in K.sensors.items() if sn.kit_connections and sn.blocks)
VERBS = ["lets build", "i want to make", "help me create"]


def guide_for(name: str) -> str:
    return (f"**Parts and wiring**\n- {name} (input): x\n\n**Blocks**\n1. **Start**: begin.\n2. **Repeat while / until**: loop.\n3. **If ... do**: check.\n4. **Print text**: show.\n\n**Test**\nTry it.")


def sent(llm, i=-1) -> str:
    return "\n".join(m["content"] for m in llm.calls[i])


def test_the_matrix_covers_many_sensors():
    assert len(SENSORS) >= 20, len(SENSORS)


@pytest.mark.asyncio
async def test_every_sensor_can_be_followed_step_by_step(retriever):  # noqa: F811
    """Build "<verb> a <sensor name> project", then first step / done / done / repeat: the guide is remembered, the step moves, a repeat is free."""
    bad = []
    for n, sid in enumerate(SENSORS):
        name = K.sensors[sid].name.split(" (")[0]
        llm = FakeLLM(guide_for(name))
        svc = build(retriever, llm, **ON)
        sess = f"mx-{n}"
        await turn(svc, f"{VERBS[n % 3]} a {name.lower()} project", sess)
        st = await svc.sessions.get(STU.user_id, sess)
        if len(st.guide) < 4 or st.activity_kind != "guide":
            bad.append((sid, "guide not remembered", st.guide, st.activity_kind))
            continue
        llm.reply = "Start by dragging in the first block."
        await turn(svc, "what is the first step", sess)
        first = sent(llm)
        llm.reply = "Now place the pin block under it."
        await turn(svc, "done next", sess)
        second = sent(llm)
        calls = len(llm.calls)
        again = await turn(svc, "can you repeat that", sess)
        if "step 1 of 5" not in first.lower() or "step 2 of 5" not in second.lower():
            bad.append((sid, "step note", re.findall(r"STEP NOTE[^\n]*", first + second)))
        if len(llm.calls) != calls or again["answer"] != "Now place the pin block under it.":
            bad.append((sid, "repeat not free / not identical"))
        # the model is never given ANOTHER sensor's facts as the project
        others = [K.sensors[o].name.split(" (")[0] for o in SENSORS if o != sid and K.sensors[o].name.split(" (")[0].lower() not in name.lower()]
        facts = sent(llm, -3).split("KIT FACTS:")[-1] if "KIT FACTS:" in sent(llm, -3) else ""
        leaked = [o for o in others if f"SENSOR RECORD: {o}" in facts]
        if leaked:
            bad.append((sid, "another sensor's record", leaked))
    assert not bad, bad[:5]


@pytest.mark.asyncio
async def test_a_new_topic_replaces_the_guide_for_every_sensor(retriever):  # noqa: F811
    """Guide for sensor A, then a problem statement answered with a parts list: the old guide must be gone and the activity is the new list."""
    bad = []
    parts = "Here are the parts:\n- **Motion**: detects people.\n- **Buzzer**: sounds an alert.\n- **LDR**: senses light.\n\nWhich one would you like to start with?"
    for n, sid in enumerate(SENSORS[:30]):
        name = K.sensors[sid].name.split(" (")[0]
        llm = FakeLLM(guide_for(name))
        svc = build(retriever, llm, **ON)
        sess = f"mt-{n}"
        await turn(svc, f"lets build a {name.lower()} project", sess)
        llm.reply = parts
        await turn(svc, "i have a problem statement, i want to create a smart home application how to do it", sess)
        st = await svc.sessions.get(STU.user_id, sess)
        if st.guide or st.activity_kind != "list":
            bad.append((sid, st.activity_kind, len(st.guide)))
    assert not bad, bad[:5]


@pytest.mark.asyncio
async def test_examples_beat_create_for_every_sensor(retriever):  # noqa: F811
    from app.llm.prompts import BUILD_SYSTEM
    bad = []
    for n, sid in enumerate(SENSORS[:30]):
        name = K.sensors[sid].name.split(" (")[0].lower()
        llm = FakeLLM("Here are 3 ideas:\n1. **A**: x\n2. **B**: y\n3. **C**: z")
        svc = build(retriever, llm, **ON)
        await turn(svc, f"i want to create an application using the {name} give some examples", f"me-{n}")
        if llm.calls and llm.calls[-1][0]["content"] == BUILD_SYSTEM:
            bad.append(sid)
    assert not bad, bad[:8]


@pytest.mark.asyncio
async def test_every_sensor_gets_the_whole_guide_when_the_student_asks_for_all_the_steps(retriever):  # noqa: F811
    """"<verb> a <sensor> project, give me all the steps in one go": the full guide (BUILD prompt + the all-at-once note), never a parts list with an offer."""
    from app.llm.prompts import BUILD_SYSTEM
    bad = []
    tails = [", give me all the steps in one go", ". i want all the steps at once, not step by step", " - the full guide in one message please"]
    for n, sid in enumerate(SENSORS):
        name = K.sensors[sid].name.split(" (")[0]
        llm = FakeLLM(guide_for(name))
        svc = build(retriever, llm, **ON)
        d = await turn(svc, f"{VERBS[n % 3]} a {name.lower()} project{tails[n % 3]}", f"ma-{n}")
        if not llm.calls or llm.calls[-1][0]["content"] != BUILD_SYSTEM or "ALL the steps at once" not in sent(llm) or not d["answer"].startswith("Here are all the steps"):
            bad.append((sid, d["answer"][:60]))
    assert not bad, bad[:5]
