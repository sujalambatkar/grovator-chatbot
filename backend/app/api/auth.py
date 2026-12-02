"""Single login. The credentials live in the ENVIRONMENT (LOGIN_EMAIL / LOGIN_PASSWORD), are checked here, and are never sent to or stored in the frontend.
A correct login returns the same kind of JWT as everything else (`core/auth.py`); the id inside is a hash, never the e-mail.
While a login is configured the open demo session is closed (api/demo.py), so the form cannot be skipped."""
import asyncio
import hashlib
import hmac
import time

import jwt
from fastapi import APIRouter, HTTPException, Request
from pydantic import BaseModel, Field

router = APIRouter(prefix="/auth", tags=["auth"])

MAX_FAILS = 5          # wrong attempts per client ...
WINDOW_S = 300         # ... in this many seconds, then 429
TOKEN_TTL_S = 12 * 3600


class LoginBody(BaseModel):
    email: str = Field(default="", max_length=200)
    password: str = Field(default="", max_length=200)


def login_configured(settings) -> bool:
    return bool(settings.login_email and settings.login_password)


def _same(a: str, b: str) -> bool:
    return hmac.compare_digest(a.encode("utf-8"), b.encode("utf-8"))


@router.get("/status")
async def status(request: Request) -> dict:
    return {"login_required": login_configured(request.app.state.settings)}


@router.post("/login")
async def login(body: LoginBody, request: Request) -> dict:
    s = request.app.state.settings
    if not login_configured(s):
        raise HTTPException(status_code=404, detail="Not found")
    fails: dict[str, list[float]] = request.app.state.__dict__.setdefault("login_fails", {})   # per app instance
    who = request.client.host if request.client else "?"
    now = time.time()
    recent = [t for t in fails.get(who, []) if now - t < WINDOW_S]
    if len(recent) >= MAX_FAILS:
        raise HTTPException(status_code=429, detail="Too many attempts. Please wait a few minutes and try again.", headers={"Retry-After": str(WINDOW_S)})
    email = body.email.strip().lower()
    ok_email = _same(email, s.login_email.strip().lower())    # both are always compared: the reply never says which one was wrong
    ok_pass = _same(body.password, s.login_password)
    if not (ok_email and ok_pass):
        fails[who] = [*recent, now]
        await asyncio.sleep(0.4)
        raise HTTPException(status_code=401, detail="Wrong email or password")
    fails.pop(who, None)
    uid = "u" + hashlib.sha256(email.encode()).hexdigest()[:12]
    claims = {"sub": uid, "org_id": s.login_org, "exp": int(now) + TOKEN_TTL_S}
    return {"token": jwt.encode(claims, s.jwt_secret, algorithm=s.jwt_algorithm), "expires_in": TOKEN_TTL_S}
