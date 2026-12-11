"""DEV/E2E ONLY: the real FastAPI app with a deterministic stand-in for Claude (no API key, no quota).
Answers are built from the retrieved CONTEXT so they are grounded and pass the output guard.
Run: uvicorn scripts.serve_fake:app --port 8000"""
import asyncio
import json
import os
import random
import re

from app.config import Settings
from app.llm import prompts as P
from app.llm.llm_client import LLMResult
from app.main import create_app
from app.rag.tokens import count_tokens

DELAY_S = float(os.environ.get("FAKE_LLM_DELAY_S", "0"))   # load tests: how long a pretend Claude call takes


async def _think() -> None:
    if DELAY_S:
        await asyncio.sleep(DELAY_S * random.uniform(0.7, 1.3))


class DevFakeLLM:
    def _res(self, text: str, messages) -> LLMResult:
        return LLMResult(text=text, model="dev-fake", latency_ms=1, output_tokens=count_tokens(text),
                         input_tokens=sum(count_tokens(m["content"]) for m in messages))

    async def chat(self, *, model, messages, max_tokens, json_mode=False):
        await _think()
        sys_, user = messages[0]["content"], messages[-1]["content"]
        if sys_ == P.ROUTER_SYSTEM:
            msg = user.split("MESSAGE: ", 1)[-1].strip()
            return self._res(json.dumps({"intent": "platform_faq", "query": msg, "reply": ""}), messages)
        return self._res("Summary: " + user.split("USER: ", 1)[-1].splitlines()[0][:80], messages)

    async def answer(self, messages):
        await _think()
        return self._res(self._reply(messages), messages)

    async def answer_stream(self, messages):
        await _think()
        res = self._res(self._reply(messages), messages)
        yield "delta", res.text
        yield "done", res

    @staticmethod
    def _reply(messages) -> str:
        ctx = messages[-1]["content"].split("CONTEXT:\n", 1)[-1].split("\n\nQUESTION:", 1)[0]
        first = re.sub(r"^\[\d+\]\s*", "", ctx.splitlines()[0])
        body = first.split(": ", 1)[-1]
        sents = re.split(r"(?<=[.!?])\s+", body)
        return " ".join(sents[:3]).strip() or "I don't have that information right now."


# generous limits for dev/E2E; a load test sets REAL_LIMITS=1 to run with the configured ones
limits = {} if os.environ.get("REAL_LIMITS") else {"rate_limit_user_per_min": 1000, "rate_limit_ip_per_min": 1000}
app = create_app(llm=DevFakeLLM(), settings=Settings(usage_log_dir="", demo_mode=True, **limits))
