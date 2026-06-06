"""
HTTP authentication helpers for API Token auth.

Two surfaces:

1. `get_current_token` — a FastAPI dependency. Use it on a route with
   `Depends(get_current_token)` to require a valid token. Returns the
   `ApiToken` row. Raises 401 on missing/invalid/expired/revoked tokens.

2. `require_scope(scope)` — dependency factory. Use it AFTER `get_current_token`
   to enforce that the token has the named scope. Raises 403 on scope mismatch.

Routes that should not require auth (e.g. health checks, token creation
during bootstrap) simply don't include the dependency.
"""

from typing import Optional, Callable, List

from fastapi import Depends, HTTPException, Request, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import extract_bearer_token
from app.core.database import get_db
from app.models.api_token import ApiToken
from app.services.token_service import TokenService


# `auto_error=False` so we can return our own 401 with consistent body shape
_bearer_scheme = HTTPBearer(auto_error=False)


async def get_current_token(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer_scheme),
    db: AsyncSession = Depends(get_db),
) -> ApiToken:
    """
    FastAPI dependency: extract, validate, and return the current API token.

    - 401 if the Authorization header is missing or malformed
    - 401 if the token is unknown, revoked, or expired
    - 200 with the `ApiToken` row on success
    """
    if credentials is None:
        # Fall back to extracting from a raw header (in case a proxy stripped the bearer scheme)
        raw = request.headers.get("Authorization") or request.headers.get("authorization")
        token_str = extract_bearer_token(raw)
    else:
        token_str = credentials.credentials

    if not token_str:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing or malformed Authorization header",
            headers={"WWW-Authenticate": "Bearer"},
        )

    svc = TokenService(db)
    row = await svc.validate_token(token_str)
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return row


def require_scope(scope: str) -> Callable:
    """
    Dependency factory: enforce a scope on the current token.

    Use as: `Depends(require_scope("projects:write"))` AFTER `get_current_token`.
    """
    async def _checker(token: ApiToken = Depends(get_current_token)) -> ApiToken:
        # Pure scope check — no service or DB access needed.
        if not scope:
            return token
        scopes: List[str] = list(token.scopes or [])
        if "*" in scopes or scope in scopes:
            return token
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=f"Token missing required scope: {scope}",
        )
    return _checker
