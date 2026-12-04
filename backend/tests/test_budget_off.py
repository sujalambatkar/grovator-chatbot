"""3 Dec: the owner is the only user for now: a daily budget of 0 means NO LIMIT (it used to mean "exceeded at once")."""
import pytest
from fakeredis import aioredis

from app.core.abuse import TokenBudget
from app.core.auth import Principal

P = Principal(user_id="u1", org_id="o1")


@pytest.mark.asyncio
async def test_zero_means_no_limit():
    b = TokenBudget(aioredis.FakeRedis(decode_responses=True), 0, 0)
    await b.record(P, 10_000_000)
    assert await b.exceeded(P) is False


@pytest.mark.asyncio
async def test_a_positive_limit_still_applies_to_user_and_org():
    r = aioredis.FakeRedis(decode_responses=True)
    b = TokenBudget(r, 100, 0)
    await b.record(P, 100)
    assert await b.exceeded(P) is True                     # the user limit
    b2 = TokenBudget(aioredis.FakeRedis(decode_responses=True), 0, 100)
    await b2.record(Principal(user_id="x", org_id="o1"), 100)
    assert await b2.exceeded(Principal(user_id="y", org_id="o1")) is True      # the organisation limit
