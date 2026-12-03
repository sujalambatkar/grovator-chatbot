import json
import os
import time
from pathlib import Path

# Phase 2-4 suites assert baseline behaviour: run them with the Phase 5 optimisations off.
# Phase 5 tests switch them on explicitly via Settings(...).
for _flag in ("ENABLE_SEMANTIC_CACHE", "ENABLE_ROUTER_SHORTCUT", "LAZY_SUMMARY", "ENABLE_COMPRESSION", "ENABLE_CANNED", "ENABLE_RESOLVE_LLM", "ENABLE_CONVERSE", "ENABLE_SELECT_LLM"):
    os.environ[_flag] = "false"
os.environ["USAGE_LOG_DIR"] = ""
os.environ["HISTORY_TURNS"] = "2"           # the legacy suites assert a 2-turn window; production default is 4
os.environ["APP_KNOWLEDGE_DIR"] = ""        # the application assistant has its own tests (test_appkb.py); mechanics suites run without it
os.environ["SUMMARY_MODE"] = "llm"          # legacy suites assert LLM summaries
os.environ["TOKEN_ESTIMATE_FACTOR"] = "1.05"  # FakeLLM counts with tiktoken itself, so its tokens are ~tiktoken's (Claude needs 1.8)
os.environ["LOGIN_EMAIL"] = ""              # a developer's local login (.env) must never change test results
os.environ["LOGIN_PASSWORD"] = ""
os.environ["DEMO_MODE"] = "false"           # a developer's local .env must never change test results

import jwt
import pytest
import pytest_asyncio

from app.config import get_settings
from app.core.auth import Principal
from app.llm.llm_client import LLMResult
from app.llm.prompts import RESOLVE_SYSTEM, ROUTER_SYSTEM, SELECT_SYSTEM, SUMMARY_SYSTEM
from app.rag.ingest import ingest
from app.rag.retriever import HybridRetriever
from app.rag.store import KnowledgeStore, make_client
from app.rag.tokens import count_tokens

# The mechanics suites run against a small SYNTHETIC corpus (a fixture), not the real gateway dataset in knowledge_src/.
# Hardware behaviour is tested separately (test_hardware.py) against the real dataset.
KNOWLEDGE_DIR = Path(__file__).resolve().parent / "fixtures" / "knowledge_synthetic"
os.environ["KNOWLEDGE_DIR"] = str(KNOWLEDGE_DIR)


class FakeLLM:
    """Scripted stand-in for Claude. Records calls; never hits the network.

    router_fn(user_content) -> dict lets a test script the router's JSON (default: platform_faq,
    query = the raw message).
    """

    def __init__(self, reply: str = "Fake answer.", router_fn=None) -> None:
        self.reply = reply
        self.router_fn = router_fn
        self.calls: list[list[dict[str, str]]] = []        # answer-model prompts
        self.router_calls: list[str] = []                   # router user contents
        self.summary_calls: list[str] = []                  # summary user contents
        self.resolve_calls: list[str] = []                  # follow-up rewrite inputs (chat/resolve.py)
        self.resolve_fn = None
        self.select_calls: list[str] = []                   # project -> parts selection inputs
        self.select_fn = None
        self.select_error: Exception | None = None
        self.router_error: Exception | None = None

    async def chat(self, *, model, messages, max_tokens, json_mode=False):
        sys_, user = messages[0]["content"], messages[-1]["content"]
        if sys_ == ROUTER_SYSTEM:
            if self.router_error:
                raise self.router_error
            self.router_calls.append(user)
            msg = user.split("MESSAGE: ", 1)[1]
            data = self.router_fn(user) if self.router_fn else {"intent": "platform_faq", "query": msg}
            text = json.dumps(data)
        elif sys_ == SELECT_SYSTEM:
            if self.select_error:
                raise self.select_error
            self.select_calls.append(user)
            text = json.dumps(self.select_fn(user) if self.select_fn else {"ids": []})
        elif sys_ == RESOLVE_SYSTEM:
            self.resolve_calls.append(user)
            text = json.dumps({"question": self.resolve_fn(user) if getattr(self, "resolve_fn", None) else user.split("LAST MESSAGE: ", 1)[1]})
        elif sys_ == SUMMARY_SYSTEM:
            self.summary_calls.append(user)
            text = f"Summary: {user.split('USER: ', 1)[1].splitlines()[0]}"
        else:
            raise AssertionError("unexpected chat() call")
        return LLMResult(text=text, model=model, input_tokens=count_tokens(user), output_tokens=count_tokens(text), latency_ms=1)

    def _result(self, messages) -> LLMResult:
        return LLMResult(
            text=self.reply, model="fake-120b",
            input_tokens=sum(count_tokens(m["content"]) for m in messages),
            output_tokens=count_tokens(self.reply), latency_ms=1,
        )

    async def answer(self, messages):
        self.calls.append(messages)
        return self._result(messages)

    async def answer_stream(self, messages):
        self.calls.append(messages)
        for word in self.reply.split(" "):
            yield "delta", word + " "
        yield "done", self._result(messages)


@pytest_asyncio.fixture(scope="session")
async def retriever() -> HybridRetriever:
    s = get_settings()
    r = HybridRetriever(KnowledgeStore(make_client("memory"), s.knowledge_collection))
    await ingest(KNOWLEDGE_DIR, r)
    return r


def make_principal(**kw) -> Principal:
    return Principal(**{"user_id": "u-student", "org_id": "org1", **kw})


def make_token(**kw) -> str:
    claims = {"sub": "u-student", "org_id": "org1", "exp": int(time.time()) + 3600, **kw}
    return jwt.encode(claims, get_settings().jwt_secret, algorithm=get_settings().jwt_algorithm)


@pytest.fixture
def fake_llm() -> FakeLLM:
    return FakeLLM()


def all_llm_calls(llm: "FakeLLM") -> int:
    """Total LLM invocations of any kind (router, summary, answer)."""
    return len(llm.calls) + len(llm.router_calls) + len(llm.summary_calls)
