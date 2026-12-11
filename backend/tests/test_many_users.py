"""Many students at once: a school shares one IP, bursts queue for Claude, and a busy Claude says when to retry."""
import asyncio

import httpx
import pytest

from app.config import Settings
from app.llm import llm_client
from app.llm.llm_client import AnthropicLLMClient
from app.memory.session import make_redis

MSG = [{"role": "user", "content": "x"}]


def settings(**kw):
    return Settings(_env_file=None, anthropic_api_key="k", usage_log_dir="", **kw)


def ok():
    return httpx.Response(200, json={"content": [{"type": "text", "text": "Hi"}], "usage": {"input_tokens": 1, "output_tokens": 1}})


async def waits_for(monkeypatch, status: int, headers: dict) -> list[float]:
    """The pauses the client takes when Claude refuses once with `status`, then answers."""
    slept, calls = [], []

    async def sleep(s):
        slept.append(s)

    def handler(req):
        calls.append(1)
        return httpx.Response(status, headers=headers) if len(calls) == 1 else ok()

    monkeypatch.setattr(llm_client.asyncio, "sleep", sleep)
    c = AnthropicLLMClient(settings(), http=httpx.AsyncClient(transport=httpx.MockTransport(handler)))
    assert (await c.chat(model="m", messages=MSG, max_tokens=5)).text == "Hi"
    return slept


def test_one_school_ip_is_not_limited_to_a_handful_of_students():
    s = settings()
    assert s.rate_limit_ip_per_min >= 500 * 4          # 500 students, 4 messages a minute each, one public IP
    assert s.rate_limit_user_per_min == 20             # one student still cannot flood
    assert s.daily_token_budget_org >= 500 * 15 * 800  # 15 model answers per student per day


def test_claude_connections_are_sized_for_a_burst_and_waiting_for_one_is_not_an_error_after_20s():
    http = AnthropicLLMClient(settings(llm_max_connections=250, llm_queue_timeout_s=60))._http
    assert http._transport._pool._max_connections == 250
    assert http.timeout.pool == 60 and http.timeout.read == 20


@pytest.mark.asyncio
@pytest.mark.parametrize("status", [429, 529])
async def test_a_busy_claude_is_retried_after_the_time_it_asks_for(monkeypatch, status):
    (wait,) = await waits_for(monkeypatch, status, {"retry-after": "3"})
    assert 3 <= wait <= 4                              # what it asked, plus jitter so 500 requests do not return together


@pytest.mark.asyncio
async def test_a_huge_or_unreadable_retry_after_never_hangs_the_student(monkeypatch):
    assert (await waits_for(monkeypatch, 429, {"retry-after": "600"}))[0] <= 9
    assert (await waits_for(monkeypatch, 429, {"retry-after": "soon"}))[0] <= 1.5


@pytest.mark.asyncio
@pytest.mark.parametrize("url", ["memory", "redis://127.0.0.1:6379/15"])
async def test_hundreds_of_redis_calls_in_the_same_instant_all_succeed(url):
    """Load test 11 Dec: redis-py stops at 100 connections and raised "Too many connections" (HTTP 500)."""
    r = make_redis(url)
    try:
        await r.ping()
    except Exception:  # noqa: BLE001
        pytest.skip("no local Redis server")
    try:
        # BLPOP on an empty list holds its connection for the whole wait, so all 600 are in use at once
        assert await asyncio.gather(*(r.blpop(["grovator:test:empty"], timeout=0.2) for _ in range(600))) == [None] * 600
    finally:
        await r.aclose()
