"""3 Dec: "give me all the steps in one go" must be obeyed: the WHOLE guide in one answer, not a parts list plus an offer to go step by step.
The student chooses the mode: step by step (default) or everything at once."""
import pytest

from tests.conftest import FakeLLM
from tests.test_appkb import GENERIC, build, turn
from tests.test_generic_kb import retriever  # noqa: F401  (fixture)
from tests.test_hardware import STU

ON = dict(enable_converse=True, **{**GENERIC, "history_turns": 6})
GUIDE = ("**Parts and wiring**\n- Ultrasonic Sensor (input): x\n- Buzzer (output): y\n\n**Blocks**\n1. **Start**: begin the program.\n"
         "2. **Set Ultrasonic Sensor as Echo Input at Pin and Trigger Output at Pin**: set the sensor pins.\n3. **Set Buzzer as Output at Pin**: set the buzzer pin.\n"
         "4. **Repeat while / until**: loop the check.\n5. **Get Distance with Echo and Trigger Pin**: read the distance.\n6. **If ... do**: compare the distance.\n"
         "7. **Turn On/Off Buzzer**: sound it.\n\n**Test**\nMove an object toward the sensor.")
PARTS = "Parts for a smart home:\n- **Motion**: detects people.\n- **Buzzer**: sounds an alert.\n- **LDR**: senses light.\n\nWhich one would you like to start with?"


def sent(llm, i=-1) -> str:
    return "\n".join(m["content"] for m in llm.calls[i])


def system(llm, i=-1) -> str:
    return llm.calls[i][0]["content"]


from app.chat.service import _ALL_STEPS


@pytest.mark.parametrize("m", ["give me all the steps in one go", "i want all the steps at once", "give me the full steps", "just give me the whole process",
                               "not step by step, give everything", "all the remaining steps please", "show me the rest of the steps", "i dont want step by step",
                               "give me the complete guide in one message", "all steps"])
def test_asking_for_everything_at_once_is_recognised(m):
    assert _ALL_STEPS.search(m), m


@pytest.mark.parametrize("m", ["what is the first step", "step by step please", "done next", "list all the sensors", "all the sensors required for a smart home",
                               "i want to build a parking helper", "explain step 3"])
def test_other_messages_are_not(m):
    assert not _ALL_STEPS.search(m), m


@pytest.mark.asyncio
@pytest.mark.parametrize("q", ["I want to build a parking helper, give me all the steps in one go", "lets build a parking helper. i want all the steps at once not step by step",
                               "how do i build a parking alarm? give me the full guide in one message"])
async def test_a_named_project_gets_the_whole_guide_at_once(retriever, q):  # noqa: F811
    from app.llm.prompts import BUILD_SYSTEM
    llm = FakeLLM(GUIDE)
    d = await turn(build(retriever, llm, **ON), q, "all-1")
    assert system(llm) == BUILD_SYSTEM
    assert "ALL the steps at once" in sent(llm)
    assert d["answer"].split("\n")[0].startswith("Here are all the steps"), d["answer"][:120]
    assert "Which one would you like to start with" not in d["answer"] and "step by step" not in d["answer"].split("\n")[0]


@pytest.mark.asyncio
async def test_after_a_parts_list_all_the_steps_means_a_first_project_from_those_parts(retriever):  # noqa: F811
    from app.llm.prompts import BUILD_SYSTEM
    llm = FakeLLM(PARTS)
    svc = build(retriever, llm, **ON)
    await turn(svc, "i have a problem statement, i want to create a smart home application how to do it", "all-2")
    llm.reply = GUIDE
    d = await turn(svc, "give me all the steps in one go", "all-2")
    assert system(llm) == BUILD_SYSTEM and "- Motion" in sent(llm) and "ALL the steps at once" in sent(llm)
    assert d["answer"].startswith("Here are all the steps")


@pytest.mark.asyncio
async def test_with_a_guide_in_the_chat_the_steps_are_listed_from_it_for_free(retriever):  # noqa: F811
    llm = FakeLLM(GUIDE)
    svc = build(retriever, llm, **ON)
    await turn(svc, "lets do parking distance alarm project", "all-3")
    llm.reply = "**Step 1 of 8: Start**\n- Do: drag it."
    await turn(svc, "what is the first step", "all-3")
    llm.reply = "**Step 2 of 8: Set pins**\n- Do: pins."
    await turn(svc, "done next", "all-3")
    n = len(llm.calls)
    d = await turn(svc, "give me all the remaining steps", "all-3")
    assert len(llm.calls) == n, "0 tokens: the steps come from the guide"
    a = d["answer"]
    assert a.startswith("Here are the remaining steps, from step 3") and "Repeat while / until" in a and "**Step 3**" in a
    assert "Set Buzzer" in a and "Start" not in a.split("\n", 1)[1].split("Repeat")[0].replace("Set Ultrasonic", "")   # steps 1 and 2 are not repeated
    d2 = await turn(svc, "give me all the steps", "all-3")
    assert d2["answer"].startswith("Here are all the steps, in one go") and "Start" in d2["answer"] and "Test" in d2["answer"]


@pytest.mark.asyncio
async def test_a_project_the_files_do_not_map_still_gets_parts_and_all_the_steps(retriever):  # noqa: F811
    from app.llm.prompts import OUTLINE_SYSTEM
    llm = FakeLLM("**Parts**\n- x\n\n**Steps**\n1. a\n2. b")
    await turn(build(retriever, llm, **ON), "i want to build a smart classroom, give me all the steps at once", "all-4")
    assert system(llm) == OUTLINE_SYSTEM and "KIT PARTS" in sent(llm)


def test_the_outline_prompt_forbids_asking_to_go_step_by_step():
    from app.llm.prompts import OUTLINE_SYSTEM
    low = OUTLINE_SYSTEM.lower()
    assert "all the steps" in low and "do not ask" in low and "no block names" in low


@pytest.mark.asyncio
async def test_step_by_step_is_still_the_default(retriever):  # noqa: F811
    llm = FakeLLM(GUIDE)
    d = await turn(build(retriever, llm, **ON), "i want to build a parking helper", "all-5")
    assert "ALL the steps at once" not in sent(llm) and d["answer"].startswith("Great idea!")


@pytest.mark.asyncio
@pytest.mark.parametrize("again", ["i want to do the same with a self driving car", "lets build the same for a smart door", "can we make the same thing for a classroom"])
async def test_do_the_same_keeps_the_all_at_once_mode(retriever, again):  # noqa: F811
    llm = FakeLLM(GUIDE)
    svc = build(retriever, llm, **ON)
    await turn(svc, "i want to create a smart parking system, give me all the steps in one go", "all-6")
    d = await turn(svc, again, "all-6")
    assert "ALL the steps at once" in sent(llm) and d["answer"].startswith("Here are all the steps"), d["answer"][:80]


@pytest.mark.asyncio
async def test_after_step_by_step_the_same_stays_step_by_step(retriever):  # noqa: F811
    llm = FakeLLM(GUIDE)
    svc = build(retriever, llm, **ON)
    await turn(svc, "i want to build a parking helper", "all-7")
    d = await turn(svc, "i want to do the same with a self driving car", "all-7")
    assert "ALL the steps at once" not in sent(llm) and d["answer"].startswith("Great idea!")
