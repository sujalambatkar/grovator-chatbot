"""Short-term memory: rolling summary + the last HISTORY_TURNS raw turns (default 4), in Redis, keyed by (user_id, session_id).
Including user_id in the key means a guessed session_id can never expose another user's context."""
import json
import os
import re
from dataclasses import asdict, dataclass, field

SESSION_ID_RE = re.compile(r"^[A-Za-z0-9_-]{8,64}$")
MAX_TURNS = max(1, int(os.environ.get("HISTORY_TURNS", "6")))  # older turns are folded into the rolling summary


@dataclass
class Turn:
    user: str
    assistant: str


@dataclass
class SessionState:
    summary: str = ""
    turns: list[Turn] = field(default_factory=list)
    focus: list[str] = field(default_factory=list)  # device keys being discussed (so 'it', 'what next?' resolve)
    history_tokens: int = 0  # tokens of every completed turn: what a 'send the full chat every time' bot would resend
    sensor: str = ""  # the catalog sensor this chat is about (set when a question names or resolves one); "it" means this sensor
    question: str = ""  # the student's last REAL question (not "yes", not a complaint): what "yes all those" / "i didnt ask this" refer to
    topic: str = ""  # the problem / application the chat is about ("smart home app"): kept for the whole chat
    awaiting: list[str] = field(default_factory=list)  # what the bot's last answer offered or asked ("Which sensors...", "What each sensor does"); [] = nothing open
    guide: list[str] = field(default_factory=list)  # the numbered steps of the last build guide the bot gave (the student follows them one by one)
    activity_kind: str = ""  # what the chat is working on NOW: "guide" (a build guide with steps) | "list" (ideas / parts the bot listed) | "" (facts only); replaced, never patched
    activity_sensors: list[str] = field(default_factory=list)  # the kit sensors of that activity, from the bot's own answer
    all_mode: bool = False  # the last build guide was given ALL AT ONCE: "do the same for X" keeps that mode
    on_steps: bool = False  # the LAST answer was a guide or one of its steps: only then do soft words ("ok", "stuck", "what if it fails") mean the current step
    step: int = 0  # the step the student is on (1-based; 0 = not started)
    answers: dict = field(default_factory=dict)  # question key -> {answer, sources, intent, grounded}: model answers of THIS session, reused for a repeat (0 tokens)


REDIS_MAX_CONNECTIONS = 200   # per server process
REDIS_WAIT_S = 20             # longest wait for a free connection


def make_redis(url: str):
    if url == "memory":
        import fakeredis.aioredis

        # in-process, a "connection" costs nothing: never refuse one (the default limit is 100)
        return fakeredis.aioredis.FakeRedis(decode_responses=True, max_connections=100_000)
    import redis.asyncio as redis

    # BlockingConnectionPool: a burst WAITS for a free connection; the default pool raises "Too many connections" at 100
    pool = redis.BlockingConnectionPool.from_url(url, decode_responses=True, max_connections=REDIS_MAX_CONNECTIONS,
                                                 timeout=REDIS_WAIT_S)
    return redis.Redis(connection_pool=pool)


class SessionStore:
    def __init__(self, redis, ttl_s: int) -> None:
        self.r, self.ttl = redis, ttl_s

    @staticmethod
    def _key(user_id: str, session_id: str) -> str:
        return f"grovator:sess:{user_id}:{session_id}"

    async def get(self, user_id: str, session_id: str) -> SessionState:
        raw = await self.r.get(self._key(user_id, session_id))
        if not raw:
            return SessionState()
        d = json.loads(raw)
        return SessionState(summary=d.get("summary", ""), turns=[Turn(**t) for t in d.get("turns", [])],
                            focus=list(d.get("focus", [])), history_tokens=int(d.get("history_tokens", 0)), answers=dict(d.get("answers", {})),
                            sensor=str(d.get("sensor", "")), question=str(d.get("question", "")), topic=str(d.get("topic", "")),
                            awaiting=list(d.get("awaiting", [])), guide=list(d.get("guide", [])), step=int(d.get("step", 0)), on_steps=bool(d.get("on_steps", False)), all_mode=bool(d.get("all_mode", False)),
                            activity_kind=str(d.get("activity_kind", "")), activity_sensors=list(d.get("activity_sensors", [])))

    async def save(self, user_id: str, session_id: str, state: SessionState) -> None:
        state.turns = state.turns[-MAX_TURNS:]
        await self.r.set(self._key(user_id, session_id), json.dumps(asdict(state)), ex=self.ttl)

    async def delete(self, user_id: str, session_id: str) -> None:
        await self.r.delete(self._key(user_id, session_id))


_PREFIX = "Earlier questions: "


def fold_summary(summary: str, user_msg: str, max_tokens: int) -> str:
    """Zero-token rolling summary: the list of what the user asked earlier, oldest dropped first.
    (The answers are not kept: they can be re-retrieved from the knowledge base if the topic comes back.)"""
    from app.rag.tokens import count_tokens, truncate_tokens

    items = [x for x in summary.removeprefix(_PREFIX).split(" | ") if x]
    items.append(truncate_tokens(" ".join(user_msg.split()), 30))
    while len(items) > 1 and count_tokens(_PREFIX + " | ".join(items)) > max_tokens:
        items.pop(0)
    return _PREFIX + " | ".join(items)
