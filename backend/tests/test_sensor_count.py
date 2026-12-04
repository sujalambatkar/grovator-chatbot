"""3 Dec screenshot: "how many sensor is currently available?" got "I don't have that information yet" + three random sensors, while the kit documents 59.
A count question gets the number first (and how they split), for 0 tokens, whatever the wording (singular, "number of", "total")."""
import re

import pytest

from tests.conftest import FakeLLM
from tests.test_appkb import GENERIC, build, turn
from tests.test_generic_kb import retriever  # noqa: F401  (fixture)

ON = dict(enable_converse=True, **{**GENERIC, "history_turns": 6})


@pytest.mark.asyncio
@pytest.mark.parametrize("q", ["how many sensor is currently available?", "how many sensors are there", "how many sensors do you have", "how many sensors are available in the kit",
                               "how many modules are in the kit", "number of sensors", "total sensors available", "count of sensors", "what is the total number of sensors",
                               "how many sensors and modules does grovator support", "how many devices are documented"])
async def test_a_count_question_gets_the_number_first(retriever, q):  # noqa: F811
    llm = FakeLLM("unused")
    svc = build(retriever, llm, **ON)
    d = await turn(svc, q, "sc-" + str(abs(hash(q)) % 10**6))
    total = len([s for s in svc.appkb.k.sensors.values() if s.kit_connections or s.working])
    a = d["answer"]
    assert a.startswith(f"There are **{total}**"), a[:100]
    assert "I don't have" not in a and llm.calls == [] and d["tokens_total"] == 0
    assert "list all the sensors" in a.lower()
    assert re.search(r"\*\*Input\*\*: \d+", a) and re.search(r"\*\*Output\*\*: \d+", a)


@pytest.mark.asyncio
async def test_a_count_for_one_interface_or_kind(retriever):  # noqa: F811
    llm = FakeLLM("unused")
    svc = build(retriever, llm, **ON)
    d = await turn(svc, "how many i2c sensors are there", "sc-i2c")
    n = len([s for s in svc.appkb.k.sensors.values() if (s.kit_connections or s.working) and s.interface == "I2C"])
    assert d["answer"].startswith(f"There are **{n}**") and "I2C" in d["answer"]
    d2 = await turn(svc, "how many actuators are there", "sc-out")
    m = len([s for s in svc.appkb.k.sensors.values() if (s.kit_connections or s.working) and (s.category == "Output" or not s.category)])
    assert d2["answer"].startswith(f"There are **{m}**")


@pytest.mark.asyncio
@pytest.mark.parametrize("q", ["how many pins does the ultrasonic sensor have", "how many blocks are there", "how many wires does the buzzer need"])
async def test_other_how_many_questions_keep_their_own_answers(retriever, q):  # noqa: F811
    llm = FakeLLM("A reply.")
    d = await turn(build(retriever, llm, **ON), q, "sc2-" + str(abs(hash(q)) % 10**6))
    assert not d["answer"].startswith("There are **59**") and "sensors and modules documented" not in d["answer"]


@pytest.mark.asyncio
@pytest.mark.parametrize("q", ["list all sensor", "show every sensor", "name all the sensors", "list all sensors"])
async def test_listing_wordings_with_a_singular_still_list_the_sensors(retriever, q):  # noqa: F811
    llm = FakeLLM("unused")
    d = await turn(build(retriever, llm, **ON), q, "sl-" + str(abs(hash(q)) % 10**6))
    assert "documented" in d["answer"] and llm.calls == []
