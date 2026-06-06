"""
Admin endpoints for managing API tokens.

Routes:
- POST   /api/v1/tokens       — create a new token (returns the plain token ONCE)
- GET    /api/v1/tokens       — list tokens (metadata only, no secrets)
- DELETE /api/v1/tokens/{id}  — revoke a token

These routes are intentionally NOT behind `get_current_token`, so an operator
can bootstrap the very first token before any auth is configured. In a real
deployment you would front them with an admin gateway or scope them to a
local-only network.
"""

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import get_db
from app.models.api_token import ApiToken
from app.services.token_service import TokenService, TokenError


router = APIRouter(prefix="/tokens", tags=["tokens"])


class TokenCreate(BaseModel):
    name: str = Field(..., min_length=1, max_length=100)
    scopes: List[str] = Field(default_factory=list)
    expires_at: Optional[int] = Field(
        None,
        description="Unix timestamp. None means no expiry.",
    )
    created_by: Optional[str] = Field(None, max_length=100)


class TokenOut(BaseModel):
    id: int
    prefix: str
    name: str
    scopes: List[str]
    expires_at: Optional[int]
    last_used_at: Optional[int]
    created_by: Optional[str]
    revoked: bool

    class Config:
        from_attributes = True


class TokenCreated(TokenOut):
    """The one-time response that includes the plain token."""
    token: str


@router.post("/", response_model=TokenCreated, status_code=201)
async def create_token(
    payload: TokenCreate,
    db: AsyncSession = Depends(get_db),
):
    """Create a new API token. The plain token is returned exactly once."""
    svc = TokenService(db)
    try:
        result = await svc.create_token(
            name=payload.name,
            scopes=payload.scopes,
            expires_at=payload.expires_at,
            created_by=payload.created_by,
        )
    except TokenError as e:
        raise HTTPException(status_code=400, detail=str(e))
    return TokenCreated(
        id=result.row.id,
        prefix=result.row.prefix,
        name=result.row.name,
        scopes=result.row.scopes,
        expires_at=result.row.expires_at,
        last_used_at=result.row.last_used_at,
        created_by=result.row.created_by,
        revoked=result.row.revoked,
        token=result.plain_token,
    )


@router.get("/", response_model=List[TokenOut])
async def list_tokens(
    include_revoked: bool = False,
    db: AsyncSession = Depends(get_db),
):
    """List API tokens. The plain token and bcrypt hash are never returned."""
    svc = TokenService(db)
    return await svc.list_tokens(include_revoked=include_revoked)


@router.delete("/{token_id}", status_code=204)
async def revoke_token(
    token_id: int,
    db: AsyncSession = Depends(get_db),
):
    """Revoke an API token. The row is kept for audit, but further auth attempts will fail."""
    svc = TokenService(db)
    ok = await svc.revoke_token(token_id)
    if not ok:
        raise HTTPException(status_code=404, detail="Token not found")
    return None
