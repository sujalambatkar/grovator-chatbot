from functools import lru_cache
from pathlib import Path

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # "production" turns on startup safety checks (see production_problems)
    environment: str = "development"

    # LLM: Anthropic Claude, Haiku 5.5 for both the answer and the router call. The key goes in backend/.env only.
    anthropic_api_key: str = ""
    anthropic_answer_model: str = "claude-haiku-5-5"
    anthropic_router_model: str = "claude-haiku-5-5"
    anthropic_disable_thinking: bool = True   # Claude thinks by default and the thinking uses the max_tokens budget (cut-off / empty answers); off = cheaper and complete
    llm_timeout_s: float = 20.0
    llm_max_retries: int = 3
    llm_max_connections: int = 200     # Claude calls in flight per server process; further students wait in line
    llm_queue_timeout_s: float = 60.0  # longest wait for a free connection before the call counts as failed

    # Sessions (short-term memory). "memory" = in-process fake Redis (tests/quick demo)
    redis_url: str = "memory"
    session_ttl_s: int = 86400
    summary_max_tokens: int = 120
    summary_mode: str = "extractive"  # "extractive" = free list of earlier questions; "llm" = small-model summary each eviction
    answer_total_budget: int = 1200

    # Abuse controls (Redis-backed)
    rate_limit_user_per_min: int = 20
    rate_limit_ip_per_min: int = 3000   # a whole school shares one public IP: sized for 500+ students; the per-user limit stops flooding
    trust_proxy: bool = False          # honour X-Forwarded-For only when behind your own proxy
    daily_token_budget_user: int = 100_000   # tokens per user per day; 0 = no limit
    daily_token_budget_org: int = 10_000_000   # spend cap for ALL students of one org together (about 25 model answers each for 500)
    grounding_min_support: float = 0.35  # lexical; real good answers >= 0.44, plausible hallucinations <= 0.20

    # Phase 5 token optimisations (each can be switched off; the benchmark compares on/off)
    enable_semantic_cache: bool = True
    cache_threshold: float = 0.95
    cache_ttl_s: int = 7 * 86400
    cache_max_per_scope: int = 300
    cache_followups: bool = False      # off: a cached answer to a REWRITTEN query ignores what the user actually said
    enable_router_shortcut: bool = True
    enable_select_llm: bool = True     # one small call lets the model choose the kit parts for ANY project (keyword list = fallback); named parts never pay it
    enable_resolve_llm: bool = True    # one small model call turns a short follow-up ("and the buzzer?", "why?") into a standalone question; first questions never pay it
    enable_canned: bool = True         # pre-written answers (0 tokens) for plain what-is / how-to-connect / which-pins questions
    lazy_summary: bool = True          # fold a turn into the summary only when it leaves the 2-turn window
    enable_compression: bool = True
    compress_keep_ratio: float = 0.8   # keep sentences scoring >= ratio * best sentence in the chunk
    compress_max_sents: int = 3         # core (best-matching) sentences per chunk
    compress_window: int = 1            # plus this many neighbours on each side
    compress_chunk_min: float = 0.6    # drop chunks whose best sentence scores below this (rank 1 always kept)
    usage_log_dir: str = "logs"        # JSONL per-request log; "" disables

    # Browser access (Next.js widget calls this API directly). Comma-separated origins; never "*" with auth.
    cors_origins: str = "http://localhost:3000"

    # Auth (assumed JWT shape: sub + org_id; point it at Grovator's real token format before production)
    jwt_secret: str = "dev-secret-change-me"
    jwt_algorithm: str = "HS256"

    # Vector store: "memory" = embedded (tests), otherwise a URL like http://localhost:6333
    qdrant_url: str = "memory"
    knowledge_collection: str = "knowledge"
    embedding_model: str = "BAAI/bge-small-en-v1.5"
    embedding_batch_size: int = 4      # documents embedded per step at start-up: small keeps the peak near 460 MB (2,043 MB with the library default); raise on a big host
    embedding_threads: int = 1         # onnxruntime threads for the embedding model

    # Retrieval / token budgets
    knowledge_top_k: int = 4
    min_retrieval_score: float = 0.55
    context_token_budget: int = 550
    answer_max_tokens: int = 350
    max_message_chars: int = 1000
    show_safety_warnings: bool = False   # reminder lines under answers (config/safety.yaml); off by request. Hazard stops and refusals are unaffected
    general_history_tokens: int = 200   # tokens kept of each earlier message in the general / sensor-record path (was 80)
    enable_converse: bool = True        # a follow-up that refers to the bot's own earlier answer ("first step", "done next", "why") is answered by the model reading the real chat
    followup_turn_token_budget: int = 3000   # ... and may cost this much (a first question stays under turn_token_budget)
    followup_answer_max_tokens: int = 600   # output cap for answers that must be COMPLETE (guides, idea lists, conversational steps); a cut list was the 3 Dec bug
    followup_message_tokens: int = 600  # tokens kept of each earlier ANSWER in that chat
    turn_token_budget: int = 1000       # most model tokens (input + output, every call incl. router and retries) one answer may cost; 0 = no limit
    answer_reserve_tokens: int = 300    # output room kept inside that budget (answers are asked to stay under ~200 words)
    token_estimate_factor: float = 1.8  # Claude tokens per tiktoken token: measured 1.55-1.73 on 30 Nov, plus a margin (1.7 let one answer reach 1,025)

    @property
    def answer_model(self) -> str:
        return self.anthropic_answer_model

    @property
    def router_model(self) -> str:
        return self.anthropic_router_model

    @property
    def llm_api_key(self) -> str:
        return self.anthropic_api_key

    knowledge_dir: str = str(Path(__file__).resolve().parent.parent / "knowledge_src")
    # File-based application knowledge (applications/sensors/blocks/kits/media YAML). "" switches the application assistant off.
    app_knowledge_dir: str = str(Path(__file__).resolve().parent.parent / "knowledge")
    login_email: str = ""            # single login (api/auth.py): set BOTH in the environment (.env, never committed); empty = no login form, the demo session is used
    login_password: str = ""
    login_org: str = "grokstem"
    demo_mode: bool = False            # POST /demo/session auto-login for the demo page. Never in production.


DEFAULT_JWT_SECRET = "dev-secret-change-me"


def production_problems(s: Settings) -> list[str]:
    """Things that must not be true in production. The app refuses to start if any are."""
    if s.environment.lower() != "production":
        return []
    problems = []
    if s.jwt_secret == DEFAULT_JWT_SECRET or len(s.jwt_secret) < 32:
        problems.append("JWT_SECRET must be a unique secret of at least 32 characters (it is the default or too short)")
    if not s.llm_api_key:
        problems.append("ANTHROPIC_API_KEY is not set")
    if s.redis_url == "memory":
        problems.append("REDIS_URL=memory is per-process and loses sessions, rate limits and budgets; use a real Redis")
    if s.qdrant_url == "memory":
        problems.append("QDRANT_URL=memory loses the knowledge index and cache on restart; use a real Qdrant")
    if s.demo_mode:
        problems.append("DEMO_MODE=true issues logins without credentials; it must be false in production")
    if any("localhost" in o or o.strip() == "*" for o in s.cors_origins.split(",")):
        problems.append("CORS_ORIGINS contains localhost or *; list your real frontend origin(s)")
    return problems


@lru_cache
def get_settings() -> Settings:
    return Settings()
