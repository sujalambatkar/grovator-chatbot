"""LLM clients (Groq SDK, Gemini REST, Anthropic REST): retries, timeouts, JSON mode, usage logging, fallback. `make_llm(settings)` picks one."""
import asyncio
import json
import logging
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
        temperature: float = 0.2,
        reasoning_effort: str | None = None,
    ) -> LLMResult: ...

    async def answer(self, messages: list[dict[str, str]]) -> LLMResult: ...

    def answer_stream(self, messages: list[dict[str, str]]) -> AsyncIterator[tuple[str, Any]]: ...


def _retryable(exc: Exception) -> bool:
    status = getattr(exc, "status_code", None)
    name = type(exc).__name__
    return status == 429 or (isinstance(status, int) and status >= 500) or name in (
        "APIConnectionError",
        "APITimeoutError",
        "RateLimitError",
        "InternalServerError",
    )


class GroqLLMClient:
    def __init__(self, settings: Settings, sdk_client: Any | None = None) -> None:
        self.s = settings
        if sdk_client is None:
            from groq import AsyncGroq

            sdk_client = AsyncGroq(api_key=settings.groq_api_key, timeout=settings.llm_timeout_s, max_retries=0)
        self._sdk = sdk_client

    async def chat(
        self,
        *,
        model: str,
        messages: list[dict[str, str]],
        max_tokens: int,
        json_mode: bool = False,
        temperature: float = 0.2,
        reasoning_effort: str | None = None,
    ) -> LLMResult:
        kwargs: dict[str, Any] = dict(model=model, messages=messages, max_tokens=max_tokens, temperature=temperature)
        effort = reasoning_effort or self.s.reasoning_effort
        if effort and "gpt-oss" in model:  # param only valid for reasoning models
            kwargs["reasoning_effort"] = effort
        if json_mode:
            kwargs["response_format"] = {"type": "json_object"}
        last: Exception | None = None
        for attempt in range(self.s.llm_max_retries):
            t0 = time.perf_counter()
            try:
                resp = await self._sdk.chat.completions.create(**kwargs)
                usage = resp.usage
                result = LLMResult(
                    text=resp.choices[0].message.content or "",
                    model=model,
                    input_tokens=getattr(usage, "prompt_tokens", 0),
                    output_tokens=getattr(usage, "completion_tokens", 0),
                    latency_ms=int((time.perf_counter() - t0) * 1000),
                )
                log.info(
                    "llm_call model=%s in=%d out=%d ms=%d",
                    model, result.input_tokens, result.output_tokens, result.latency_ms,
                )
                return result
            except Exception as exc:  # noqa: BLE001 - classified below
                last = exc
                if not _retryable(exc) or attempt == self.s.llm_max_retries - 1:
                    break
                await asyncio.sleep(0.5 * 2**attempt)
        raise LLMError(f"LLM call failed for {model}: {type(last).__name__}") from last

    async def answer(self, messages: list[dict[str, str]]) -> LLMResult:
        """Large model; on failure fall back to the small model with a shorter answer."""
        try:
            return await self.chat(
                model=self.s.answer_model, messages=messages, max_tokens=_out(self.s.answer_max_tokens)
            )
        except LLMError:
            short = [*messages[:-1], {**messages[-1], "content": messages[-1]["content"] + "\n(Keep it under 80 words.)"}]
            res = await self.chat(model=self.s.router_model, messages=short, max_tokens=150)
            res.fallback_used = True
            return res

    async def answer_stream(self, messages: list[dict[str, str]]) -> AsyncIterator[tuple[str, Any]]:
        """Yields ("delta", text) ... then ("done", LLMResult). If the stream fails before any
        text was sent, falls back to the non-streaming path (big model, then small model)."""
        from app.rag.tokens import count_tokens

        kwargs: dict[str, Any] = dict(
            model=self.s.answer_model, messages=messages, max_tokens=_out(self.s.answer_max_tokens),
            temperature=0.2, stream=True,
        )
        if self.s.reasoning_effort and "gpt-oss" in self.s.answer_model:
            kwargs["reasoning_effort"] = self.s.reasoning_effort
        parts: list[str] = []
        usage = None
        finish = None
        t0 = time.perf_counter()
        try:
            stream = await self._sdk.chat.completions.create(**kwargs)
            async for chunk in stream:
                usage = getattr(getattr(chunk, "x_groq", None), "usage", None) or getattr(chunk, "usage", None) or usage
                if chunk.choices and getattr(chunk.choices[0], "finish_reason", None):
                    finish = chunk.choices[0].finish_reason
                if chunk.choices and chunk.choices[0].delta and chunk.choices[0].delta.content:
                    text = chunk.choices[0].delta.content
                    parts.append(text)
                    yield "delta", text
        except Exception as exc:  # noqa: BLE001
            if parts:
                raise LLMError(f"stream interrupted: {type(exc).__name__}") from exc
            res = await self.answer(messages)
            yield "delta", res.text
            yield "done", res
            return
        text = "".join(parts)
        yield "done", LLMResult(
            text=text, model=self.s.answer_model,
            input_tokens=getattr(usage, "prompt_tokens", None) or sum(count_tokens(m["content"]) for m in messages),
            output_tokens=getattr(usage, "completion_tokens", None) or count_tokens(text),
            latency_ms=int((time.perf_counter() - t0) * 1000), finish_reason=finish,
        )


class GeminiLLMClient:
    """Google Gemini over the REST API (httpx; no SDK dependency). Same interface as GroqLLMClient.

    The answer is always consumed whole on the server (verify-then-stream), so `answer_stream` is one request that yields the full text once.
    The API key travels in a header and is never put in a URL, a log line or an exception message."""

    BASE = "https://generativelanguage.googleapis.com/v1beta"

    def __init__(self, settings: Settings, http: Any | None = None) -> None:
        self.s = settings
        if http is None:
            import httpx

            http = httpx.AsyncClient(timeout=settings.llm_timeout_s)
        self._http = http

    @staticmethod
    def _body(messages: list[dict[str, str]], max_tokens: int, temperature: float, json_mode: bool, thinking: int) -> dict[str, Any]:
        system = "\n\n".join(m["content"] for m in messages if m["role"] == "system")
        contents = [{"role": "model" if m["role"] == "assistant" else "user", "parts": [{"text": m["content"]}]}
                    for m in messages if m["role"] != "system"]
        gen: dict[str, Any] = {"maxOutputTokens": max_tokens, "temperature": temperature}
        if json_mode:
            gen["responseMimeType"] = "application/json"
        if thinking >= 0:
            gen["thinkingConfig"] = {"thinkingBudget": thinking}
        body: dict[str, Any] = {"contents": contents, "generationConfig": gen}
        if system:
            body["systemInstruction"] = {"parts": [{"text": system}]}
        return body

    async def chat(
        self, *, model: str, messages: list[dict[str, str]], max_tokens: int, json_mode: bool = False,
        temperature: float = 0.2, reasoning_effort: str | None = None,
    ) -> LLMResult:
        body = self._body(messages, max_tokens, temperature, json_mode, self.s.gemini_thinking_budget)
        url = f"{self.BASE}/models/{model}:generateContent"
        last: str = "unknown"
        for attempt in range(self.s.llm_max_retries):
            t0 = time.perf_counter()
            try:
                resp = await self._http.post(url, json=body, headers={"x-goog-api-key": self.s.gemini_api_key})
                if resp.status_code == 200:
                    data = resp.json()
                    cand = (data.get("candidates") or [{}])[0]
                    text = "".join(p.get("text", "") for p in (cand.get("content") or {}).get("parts", []))
                    u = data.get("usageMetadata") or {}
                    finish = cand.get("finishReason")
                    result = LLMResult(
                        text=text, model=model, input_tokens=int(u.get("promptTokenCount", 0)),
                        output_tokens=int(u.get("candidatesTokenCount", 0)) + int(u.get("thoughtsTokenCount", 0)),
                        latency_ms=int((time.perf_counter() - t0) * 1000),
                        finish_reason="length" if finish == "MAX_TOKENS" else (finish or None),
                    )
                    log.info("llm_call model=%s in=%d out=%d ms=%d", model, result.input_tokens, result.output_tokens, result.latency_ms)
                    return result
                last = f"HTTP {resp.status_code}"
                if not (resp.status_code == 429 or resp.status_code >= 500):
                    break  # 400/403/404: retrying cannot help (bad key, unknown model, bad request)
            except Exception as exc:  # noqa: BLE001 - network/timeout; classified by type name only (never the message: it can hold the URL)
                last = type(exc).__name__
            if attempt < self.s.llm_max_retries - 1:
                await asyncio.sleep(0.5 * 2**attempt)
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


class AnthropicLLMClient:
    """Anthropic Messages API over REST (httpx; no SDK dependency). Same interface as the other clients.

    The system prompt travels in the `system` field; the conversation must start with the user and alternate roles (consecutive messages of one role
    are joined). The API has no JSON mode: json_mode adds an instruction and the reply's code fence is stripped. As with Gemini, `answer_stream` is
    one request that yields the full text once (verify-then-stream). The API key travels in a header and is never put in a URL, a log line or an
    exception message."""

    URL = "https://api.anthropic.com/v1/messages"
    VERSION = "2023-06-01"

    def __init__(self, settings: Settings, http: Any | None = None) -> None:
        self.s = settings
        if http is None:
            import httpx

            http = httpx.AsyncClient(timeout=settings.llm_timeout_s)
        self._http = http

    @staticmethod
    def _body(model: str, messages: list[dict[str, str]], max_tokens: int, temperature: float, json_mode: bool, no_thinking: bool = True) -> dict[str, Any]:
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
        temperature: float = 0.2, reasoning_effort: str | None = None,
    ) -> LLMResult:
        body = self._body(model, messages, max_tokens, temperature, json_mode, self.s.anthropic_disable_thinking)
        headers = {"x-api-key": self.s.anthropic_api_key, "anthropic-version": self.VERSION, "content-type": "application/json"}
        last: str = "unknown"
        for attempt in range(self.s.llm_max_retries):
            t0 = time.perf_counter()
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
                if not (resp.status_code in (429, 529) or resp.status_code >= 500):
                    break  # 400/401/403/404: retrying cannot help (bad key, unknown model, bad request)
            except Exception as exc:  # noqa: BLE001 - network/timeout; classified by type name only (never the message)
                last = type(exc).__name__
            if attempt < self.s.llm_max_retries - 1:
                await asyncio.sleep(0.5 * 2**attempt)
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


def make_llm(settings: Settings):
    """The client for LLM_PROVIDER."""
    if settings.llm_provider == "anthropic":
        return AnthropicLLMClient(settings)
    return GeminiLLMClient(settings) if settings.llm_provider == "gemini" else GroqLLMClient(settings)
