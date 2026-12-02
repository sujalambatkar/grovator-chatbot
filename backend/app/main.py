import subprocess
import time
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.auth import router as auth_router
from app.api.content import router as content_router
from app.api.demo import router as demo_router
from app.content.catalog import ContentCatalog
from app.api.chat import router as chat_router
from app.chat.cache import SemanticCache
from app.chat.service import ChatService
from app.core.abuse import RateLimiter, TokenBudget
from app.core.usage import UsageTracker
from app.config import get_settings, production_problems
from app.llm.llm_client import make_llm
from app.memory.session import SessionStore, make_redis
from app.rag.ingest import ingest
from app.rag.retriever import HybridRetriever
from app.rag.store import KnowledgeStore, make_client


def create_app(llm=None, retriever: HybridRetriever | None = None, redis=None, auto_ingest: bool = True,
               settings=None) -> FastAPI:
    settings = settings or get_settings()
    if problems := production_problems(settings):
        raise RuntimeError("Refusing to start in production:\n - " + "\n - ".join(problems))

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        r = retriever
        if r is None:
            r = HybridRetriever(KnowledgeStore(make_client(settings.qdrant_url), settings.knowledge_collection))
            # In-memory store is empty on every boot; a persistent store is filled by scripts/ingest.py
            if auto_ingest and settings.qdrant_url == "memory":
                await ingest(Path(settings.knowledge_dir), r, app_root=Path(settings.app_knowledge_dir) if settings.app_knowledge_dir else None)
            elif settings.qdrant_url != "memory":
                await r.refresh_version()
        catalog = ContentCatalog(Path(settings.knowledge_dir), Path(settings.app_knowledge_dir) if settings.app_knowledge_dir else None)
        rds = redis or make_redis(settings.redis_url)
        sessions = SessionStore(rds, settings.session_ttl_s)
        app.state.limiter = RateLimiter(rds)
        budget = TokenBudget(rds, settings.daily_token_budget_user, settings.daily_token_budget_org)
        llm_client = llm or make_llm(settings)
        app.state.service = ChatService(llm_client, r, sessions, settings, budget=budget, cache=SemanticCache(rds, settings),
                                       tracker=UsageTracker(rds, settings.usage_log_dir), catalog=catalog)
        app.state.catalog = catalog
        app.state.budget = budget
        yield
        await app.state.service.drain()

    app = FastAPI(title="Grovator AI Assistant", lifespan=lifespan)
    app.state.settings = settings
    origins = [o.strip() for o in settings.cors_origins.split(",") if o.strip() and o.strip() != "*"]
    app.add_middleware(CORSMiddleware, allow_origins=origins, allow_credentials=False,
                       allow_methods=["GET", "POST", "DELETE", "OPTIONS"], allow_headers=["Authorization", "Content-Type"],
                       expose_headers=["Retry-After"], max_age=600)
    if settings.app_knowledge_dir and (Path(settings.app_knowledge_dir) / "media").is_dir():
        from fastapi.staticfiles import StaticFiles  # images of the knowledge base (lesson slides, kit photos)

        app.mount("/media", StaticFiles(directory=Path(settings.app_knowledge_dir) / "media"), name="media")
    app.include_router(auth_router)
    app.include_router(chat_router)
    app.include_router(content_router)
    app.include_router(demo_router)

    started = time.strftime("%Y-%m-%d %H:%M:%S")
    try:   # which code is this server running? (3 Dec: a server started before the fixes was tested for hours)
        sha = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=Path(__file__).parent, capture_output=True, text=True, timeout=3).stdout.strip()
    except Exception:
        sha = ""
    code_mtime = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(max(f.stat().st_mtime for f in Path(__file__).parent.rglob("*.py"))))

    @app.get("/health")
    async def health() -> dict[str, str]:
        return {"status": "ok", "started_at": started, "git": sha, "code_modified": code_mtime}

    return app


app = create_app()
