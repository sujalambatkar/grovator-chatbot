"""LLM client: Anthropic Claude over REST (retries, timeouts, JSON mode, usage logging, fallback to the router model)."""
import asyncio
import json
import logging
import random
import time
from dataclasses import dataclass
from typing import Any, AsyncIterator, Protocol

import contextvars

from app.config import Settings

# the output room the current answer may use (set per call by the turn budget, app/chat/budget.py); None = answer_max_tokens
OUTPUT_CAP: contextvars.ContextVar[int | None] = contextvars.ContextVar("output_cap", default=None)


def _out(default: int) -> int:
    cap = OUTPUT_CAP.get()
    return min(default, cap) if cap else default

log = logging.getLogger("grovator.llm")

MAX_RETRY_AFTER_S = 8.0   # a student is waiting: never pause longer than this, whatever the API asks


def _retry_pause(attempt: int, retry_after: str | None) -> float:
    """Seconds before the next try: what the API asked for (capped), else exponential backoff. Jitter keeps a burst of
    refused requests from all returning in the same instant."""
    base = 0.5 * 2**attempt
    try:
        asked = float(retry_after) if retry_after else 0.0
    except ValueError:
        asked = 0.0
    return max(base, min(asked, MAX_RETRY_AFTER_S)) + random.uniform(0, 0.5)


@dataclass
class LLMResult:
    text: str
    model: str
    input_tokens: int
    output_tokens: int
    latency_ms: int
    fallback_used: bool = False
    finish_reason: str | None = None  # "length" means the answer hit max_tokens

    def json(self) -> dict[str, Any]:
        return json.loads(self.text)


class LLMError(Exception):
    pass


class LLMClient(Protocol):
    async def chat(
        self,
        *,
        model: str,
        messages: list[dict[str, str]],
        max_tokens: int,
        json_mode: bool = False,
    ) -> LLMResult: ...

    async def answer(self, messages: list[dict[str, str]]) -> LLMResult: ...

    def answer_stream(self, messages: list[dict[str, str]]) -> AsyncIterator[tuple[str, Any]]: ...


class AnthropicLLMClient:
    """Anthropic Messages API over REST (httpx; no SDK dependency).

    The system prompt travels in the `system` field; the conversation must start with the user and alternate roles (consecutive messages of one role
    are joined). The API has no JSON mode: json_mode adds an instruction and the reply's code fence is stripped. `answer_stream` is
    one request that yields the full text once (verify-then-stream). The API key travels in a header and is never put in a URL, a log line or an
    exception message."""

    URL = "https://api.anthropic.com/v1/messages"
    VERSION = "2023-06-01"

    def __init__(self, settings: Settings, http: Any | None = None) -> None:
        self.s = settings
        if http is None:
            import httpx

            http = httpx.AsyncClient(
                timeout=httpx.Timeout(settings.llm_timeout_s, pool=settings.llm_queue_timeout_s),
                limits=httpx.Limits(max_connections=settings.llm_max_connections,
                                    max_keepalive_connections=settings.llm_max_connections),
            )
        self._http = http

    @staticmethod
    def _body(model: str, messages: list[dict[str, str]], max_tokens: int, json_mode: bool, no_thinking: bool = True) -> dict[str, Any]:
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        if json_mode:
            system = (system + "\n\n" if system else "") + "Reply with ONE valid JSON object only: no other text, no code fence."
        turns: list[dict[str, str]] = []
        for m in messages:
            if m["role"] == "system":
                continue
            role = "assistant" if m["role"] == "assistant" else "user"
            if turns and turns[-1]["role"] == role:
                turns[-1]["content"] += "\n\n" + m["content"]
            else:
                turns.append({"role": role, "content": m["content"]})
        if not turns or turns[0]["role"] != "user":   # the API requires the first message to come from the user
            turns.insert(0, {"role": "user", "content": "(start of the conversation)"})
        # no `temperature`: newer Claude models reject it ("deprecated for this model"), so the model's default is used
        body: dict[str, Any] = {"model": model, "max_tokens": max_tokens, "messages": turns}
        if system:
            body["system"] = system
        if no_thinking:   # hidden thinking counts against max_tokens: with 350 it can leave nothing for the answer
            body["thinking"] = {"type": "disabled"}
        return body

    @staticmethod
    def _unfence(text: str) -> str:
        t = text.strip()
        if t.startswith("```"):
            t = t.split("\n", 1)[1] if "\n" in t else ""
            t = t.rsplit("```", 1)[0]
        return t.strip()

    async def chat(
        self, *, model: str, messages: list[dict[str, str]], max_tokens: int, json_mode: bool = False,
    ) -> LLMResult:
        body = self._body(model, messages, max_tokens, json_mode, self.s.anthropic_disable_thinking)
        headers = {"x-api-key": self.s.anthropic_api_key, "anthropic-version": self.VERSION, "content-type": "application/json"}
        last: str = "unknown"
        for attempt in range(self.s.llm_max_retries):
            t0 = time.perf_counter()
            retry_after = None
            try:
                resp = await self._http.post(self.URL, json=body, headers=headers)
                if resp.status_code == 200:
                    data = resp.json()
                    text = "".join(b.get("text", "") for b in (data.get("content") or []) if b.get("type") == "text")
                    u = data.get("usage") or {}
                    stop = data.get("stop_reason")
                    result = LLMResult(
                        text=self._unfence(text) if json_mode else text.strip(), model=model,
                        input_tokens=int(u.get("input_tokens", 0)), output_tokens=int(u.get("output_tokens", 0)),
                        latency_ms=int((time.perf_counter() - t0) * 1000),
                        finish_reason="length" if stop == "max_tokens" else (stop or None),
                    )
                    log.info("llm_call model=%s in=%d out=%d ms=%d", model, result.input_tokens, result.output_tokens, result.latency_ms)
                    return result
                last = f"HTTP {resp.status_code}"
                retry_after = resp.headers.get("retry-after")
                if not (resp.status_code in (429, 529) or resp.status_code >= 500):
                    break  # 400/401/403/404: retrying cannot help (bad key, unknown model, bad request)
            except Exception as exc:  # noqa: BLE001 - network/timeout; classified by type name only (never the message)
                last = type(exc).__name__
            if attempt < self.s.llm_max_retries - 1:
                await asyncio.sleep(_retry_pause(attempt, retry_after))
        raise LLMError(f"LLM call failed for {model}: {last}")

    async def answer(self, messages: list[dict[str, str]]) -> LLMResult:
        try:
            return await self.chat(model=self.s.answer_model, messages=messages, max_tokens=_out(self.s.answer_max_tokens))
        except LLMError:
            short = [*messages[:-1], {**messages[-1], "content": messages[-1]["content"] + "\n(Keep it under 80 words.)"}]
            res = await self.chat(model=self.s.router_model, messages=short, max_tokens=150)
            res.fallback_used = True
            return res

    async def answer_stream(self, messages: list[dict[str, str]]) -> AsyncIterator[tuple[str, Any]]:
        res = await self.answer(messages)
        yield "delta", res.text
        yield "done", res


def make_llm(settings: Settings) -> AnthropicLLMClient:
    return AnthropicLLMClient(settings)
