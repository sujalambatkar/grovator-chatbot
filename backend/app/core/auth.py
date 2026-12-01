"""JWT -> Principal. Scope comes ONLY from the token, never from message text or the LLM."""
import jwt
from fastapi import Depends, HTTPException
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel

from app.config import Settings, get_settings


class Principal(BaseModel):
    """A student. org_id scopes rate limits, budgets and organisation-specific content."""
    user_id: str
    org_id: str


_bearer = HTTPBearer(auto_error=False)


def decode_token(token: str, settings: Settings) -> Principal:
    try:
        claims = jwt.decode(token, settings.jwt_secret, algorithms=[settings.jwt_algorithm],
                            options={"require": ["exp", "sub"]})  # a token that never expires is never valid
        return Principal(
            user_id=claims["sub"],
            org_id=claims["org_id"],
        )
    except (jwt.PyJWTError, KeyError, ValueError) as exc:
        raise HTTPException(status_code=401, detail="Invalid or missing credentials") from exc


def get_principal(
    creds: HTTPAuthorizationCredentials | None = Depends(_bearer),
    settings: Settings = Depends(get_settings),
) -> Principal:
    if creds is None:
        raise HTTPException(status_code=401, detail="Invalid or missing credentials")
    return decode_token(creds.credentials, settings)
