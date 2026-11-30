"""Anthropic client: request shape, usage mapping, JSON mode, retries, errors that never leak the key, provider selection."""
import json
import logging

import httpx
import pytest

from app.config import Settings, production_problems
from app.llm.llm_client import AnthropicLLMClient, GeminiLLMClient, GroqLLMClient, LLMError, make_llm

KEY = "sk-ant-test-key-should-never-appear-anywhere"


def settings(**kw):
    return Settings(llm_provider="anthropic", anthropic_api_key=KEY, llm_max_retries=3, usage_log_dir="", **kw)


def client(handler, **kw):
    return AnthropicLLMClient(settings(**kw), http=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


def ok(text="Hello", prompt=11, out=5, stop="end_turn"):
    return httpx.Response(200, json={"content": [{"type": "text", "text": text}], "stop_reason": stop,
                                     "usage": {"input_tokens": prompt, "output_tokens": out}})


@pytest.mark.asyncio
async def test_request_shape_and_result_mapping():
    seen = {}

    def handler(req: httpx.Request):
        seen["url"], seen["key"], seen["ver"], seen["body"] = str(req.url), req.headers.get("x-api-key"), req.headers.get("anthropic-version"), json.loads(req.content)
        return ok("Wire VCC to 5V.", prompt=120, out=30)

    c = client(handler)
    msgs = [{"role": "system", "content": "SYS"}, {"role": "user", "content": "q1"}, {"role": "assistant", "content": "a1"}, {"role": "user", "content": "q2"}]
    r = await c.chat(model="claude-sonnet-5-5", messages=msgs, max_tokens=300, temperature=0.1)
    assert seen["url"] == "https://api.anthropic.com/v1/messages" and KEY not in seen["url"]       # the key is a header, never in the URL
    assert seen["key"] == KEY and seen["ver"]
    b = seen["body"]
    assert b["system"] == "SYS" and b["model"] == "claude-sonnet-5-5" and b["max_tokens"] == 300
    assert [m["role"] for m in b["messages"]] == ["user", "assistant", "user"]                      # the system prompt is not a message
    assert "temperature" not in b   # live run 27 Nov: claude-haiku-5-5 answers 400 "`temperature` is deprecated for this model"
    assert (r.text, r.input_tokens, r.output_tokens) == ("Wire VCC to 5V.", 120, 30)


@pytest.mark.asyncio
async def test_messages_alternate_and_start_with_the_user():
    seen = {}

    def handler(req):
        seen["msgs"] = json.loads(req.content)["messages"]
        return ok()

    await client(handler).chat(model="m", max_tokens=10, messages=[
        {"role": "system", "content": "S"}, {"role": "assistant", "content": "hi"}, {"role": "user", "content": "a"}, {"role": "user", "content": "b"}])
    roles = [m["role"] for m in seen["msgs"]]
    assert roles[0] == "user" and all(x != y for x, y in zip(roles, roles[1:])), seen["msgs"]
    assert "a" in seen["msgs"][0]["content"] and "b" in seen["msgs"][-1]["content"]                # nothing is dropped


@pytest.mark.asyncio
async def test_json_mode_asks_for_json_and_strips_code_fences_and_truncation_flag():
    seen = {}

    def handler(req):
        seen["system"] = json.loads(req.content)["system"]
        return ok('```json\n{"intent":"platform_faq"}\n```', stop="max_tokens")

    r = await client(handler).chat(model="m", messages=[{"role": "system", "content": "ROUTER"}, {"role": "user", "content": "x"}], max_tokens=50, json_mode=True)
    assert "ROUTER" in seen["system"] and "JSON" in seen["system"]
    assert r.finish_reason == "length" and r.json() == {"intent": "platform_faq"}


@pytest.mark.asyncio
async def test_retries_on_429_529_and_5xx_then_succeeds(monkeypatch):
    monkeypatch.setattr("asyncio.sleep", lambda *_: _noop())
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(429 if len(calls) == 1 else 529 if len(calls) == 2 else 200, json=ok().json())

    r = await client(handler).chat(model="m", messages=[{"role": "user", "content": "x"}], max_tokens=10)
    assert r.text == "Hello" and len(calls) == 3


async def _noop():
    return None


@pytest.mark.asyncio
async def test_bad_key_or_model_is_not_retried_and_errors_never_contain_the_key(caplog):
    calls = []

    def handler(req):
        calls.append(1)
        return httpx.Response(401, json={"error": {"message": f"invalid x-api-key {KEY}"}})

    with caplog.at_level(logging.DEBUG):
        with pytest.raises(LLMError) as ei:
            await client(handler).chat(model="m", messages=[{"role": "user", "content": "x"}], max_tokens=10)
    assert len(calls) == 1 and "401" in str(ei.value)
    assert KEY not in str(ei.value) and KEY not in caplog.text


@pytest.mark.asyncio
async def test_network_errors_are_retried_and_reported_by_type_only(monkeypatch):
    monkeypatch.setattr("asyncio.sleep", lambda *_: _noop())

    def handler(req):
        raise httpx.ConnectError(f"cannot reach https://x/?key={KEY}")

    with pytest.raises(LLMError) as ei:
        await client(handler).chat(model="m", messages=[{"role": "user", "content": "x"}], max_tokens=10)
    assert "ConnectError" in str(ei.value) and KEY not in str(ei.value)


@pytest.mark.asyncio
async def test_answer_falls_back_to_the_router_model_and_stream_yields_text_then_done():
    models = []

    def handler(req):
        models.append(json.loads(req.content)["model"])
        return httpx.Response(500) if len(models) <= 3 else ok("short")

    c = client(handler, anthropic_answer_model="big", anthropic_router_model="small")
    events = [e async for e in c.answer_stream([{"role": "system", "content": "S"}, {"role": "user", "content": "q"}])]
    assert [e[0] for e in events] == ["delta", "done"] and events[0][1] == "short"
    assert models[:3] == ["big"] * 3 and models[3] == "small" and events[1][1].fallback_used


@pytest.mark.asyncio
async def test_empty_content_does_not_crash():
    r = await client(lambda req: httpx.Response(200, json={"content": [], "usage": {"input_tokens": 3}})).chat(
        model="m", messages=[{"role": "user", "content": "x"}], max_tokens=10)
    assert r.text == "" and r.input_tokens == 3


# ---------------------------------------------------------------------------------------------- provider selection
def test_provider_selection_and_model_routing():
    a = settings()
    assert isinstance(make_llm(a), AnthropicLLMClient)
    assert a.answer_model == a.anthropic_answer_model and a.router_model == a.anthropic_router_model     # every call site reads these
    assert a.llm_api_key == KEY
    assert (a.answer_model, a.router_model) == ("claude-haiku-5-5", "claude-haiku-5-5")                    # defaults: Haiku for both (cheap)
    assert isinstance(make_llm(Settings(llm_provider="gemini", usage_log_dir="")), GeminiLLMClient)
    assert isinstance(make_llm(Settings(usage_log_dir="")), GroqLLMClient)                                 # Groq stays the default
    with pytest.raises(ValueError):
        Settings(llm_provider="other")


def test_production_requires_the_anthropic_key():
    base = dict(environment="production", jwt_secret="x" * 40, platform_adapter="none", redis_url="redis://r", qdrant_url="http://q",
                cors_origins="https://app.example", usage_log_dir="")
    assert any("ANTHROPIC_API_KEY" in p for p in production_problems(Settings(llm_provider="anthropic", anthropic_api_key="", **base)))
    assert not any("API_KEY" in p for p in production_problems(Settings(llm_provider="anthropic", anthropic_api_key="k", **base)))


@pytest.mark.asyncio
async def test_hidden_thinking_is_off_by_default_and_can_be_switched_on():
    """Live run 27 Nov: claude-haiku-5-5 thinks by default and the thinking ate the 350-token answer limit ("**The id", empty answers)."""
    seen = []

    def handler(req):
        seen.append(json.loads(req.content))
        return ok()

    await client(handler).chat(model="m", messages=[{"role": "user", "content": "x"}], max_tokens=10)
    await client(handler, anthropic_disable_thinking=False).chat(model="m", messages=[{"role": "user", "content": "x"}], max_tokens=10)
    assert seen[0]["thinking"] == {"type": "disabled"} and "thinking" not in seen[1]


@pytest.mark.asyncio
async def test_thinking_blocks_are_never_part_of_the_answer():
    r = await client(lambda req: httpx.Response(200, json={"content": [{"type": "thinking", "thinking": "SECRET REASONING"}, {"type": "text", "text": "Answer."}],
                                                           "stop_reason": "end_turn", "usage": {"input_tokens": 1, "output_tokens": 2}})).chat(
        model="m", messages=[{"role": "user", "content": "x"}], max_tokens=10)
    assert r.text == "Answer."
