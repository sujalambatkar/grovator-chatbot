"""Demo-only auto login so the demo page needs no token box. Disabled unless DEMO_MODE=true, and never in production."""
import time

import jwt
from fastapi import APIRouter, HTTPException, Request

router = APIRouter(prefix="/demo", tags=["demo"])


@router.post("/session")
async def demo_session(request: Request) -> dict:
    s = request.app.state.settings
    if not s.demo_mode or s.environment.lower() == "production" or (s.login_email and s.login_password):   # a configured login cannot be skipped
        raise HTTPException(status_code=404, detail="Not found")
    claims = {"sub": "s1", "org_id": "org1", "exp": int(time.time()) + 12 * 3600}
    return {"token": jwt.encode(claims, s.jwt_secret, algorithm=s.jwt_algorithm), "name": "Demo student"}
