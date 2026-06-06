"""
TokenService — manage API tokens.

Public surface:
- create_token(): issue a new token; returns (row, plain_token)
- list_tokens(): list non-secret metadata for all tokens
- revoke_token(): mark a token revoked
- validate_token(): look up a plain token, return the row if valid
"""

import time
from typing import List, Optional, Tuple

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import (
    generate_token,
    hash_token,
    is_expired,
    token_prefix,
    verify_hash,
)
from app.models.api_token import ApiToken


class TokenError(Exception):
    """Base error for token operations."""


class TokenNotFoundError(TokenError):
    pass


class TokenCreateResult:
    """Container for the result of create_token — keeps the plain token out of the row."""
    def __init__(self, row: ApiToken, plain_token: str):
        self.row = row
        self.plain_token = plain_token


class TokenService:
    def __init__(self, db: AsyncSession):
        self.db = db

    async def create_token(
        self,
        name: str,
        scopes: Optional[List[str]] = None,
        expires_at: Optional[int] = None,
        created_by: Optional[str] = None,
    ) -> TokenCreateResult:
        """Issue a new token. The plain token is returned exactly once."""
        if not name or not name.strip():
            raise TokenError("Token name is required")
        if scopes is None:
            scopes = []
        plain, _created_at = generate_token()
        row = ApiToken(
            token_hash=hash_token(plain),
            prefix=token_prefix(plain),
            name=name.strip(),
            scopes=scopes,
            expires_at=expires_at,
            created_by=created_by,
            revoked=False,
        )
        self.db.add(row)
        await self.db.commit()
        await self.db.refresh(row)
        return TokenCreateResult(row=row, plain_token=plain)

    async def list_tokens(self, include_revoked: bool = False) -> List[ApiToken]:
        """Return all tokens, newest first. By default hides revoked tokens."""
        stmt = select(ApiToken).order_by(ApiToken.created_at.desc())
        if not include_revoked:
            stmt = stmt.where(ApiToken.revoked == False)  # noqa: E712
        result = await self.db.execute(stmt)
        return list(result.scalars().all())

    async def get_token(self, token_id: int) -> Optional[ApiToken]:
        result = await self.db.execute(select(ApiToken).where(ApiToken.id == token_id))
        return result.scalar_one_or_none()

    async def revoke_token(self, token_id: int) -> bool:
        """Mark a token revoked. Returns False if the row does not exist."""
        row = await self.get_token(token_id)
        if not row:
            return False
        row.revoked = True
        await self.db.commit()
        await self.db.refresh(row)
        return True

    async def validate_token(self, plain_token: str, now_unix: Optional[int] = None) -> Optional[ApiToken]:
        """
        Look up a plain token against the table.

        Returns the matching ApiToken row if and only if:
        - a non-revoked row with the matching bcrypt hash exists
        - the row is not expired
        Otherwise returns None.

        Updates last_used_at on success.
        """
        if not plain_token:
            return None
        # Pull candidate rows: non-revoked, plus optional expiry filter
        stmt = select(ApiToken).where(ApiToken.revoked == False)  # noqa: E712
        result = await self.db.execute(stmt)
        rows = list(result.scalars().all())
        for row in rows:
            if not verify_hash(plain_token, row.token_hash):
                continue
            if is_expired(row.expires_at, now_unix=now_unix):
                return None
            # Found a match — update last_used_at
            row.last_used_at = now_unix if now_unix is not None else int(time.time())
            await self.db.commit()
            return row
        return None

    async def token_has_scope(self, row: ApiToken, required_scope: str) -> bool:
        """A token has the required scope if its scopes list contains it, or `*` (wildcard)."""
        if not required_scope:
            return True
        if not row.scopes:
            return False
        if "*" in row.scopes:
            return True
        return required_scope in row.scopes
