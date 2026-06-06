"""Tests for the get_current_token FastAPI dependency."""

import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.auth import generate_token, hash_token
from app.core.database import get_db
from app.middleware.auth import get_current_token, require_scope
from app.models.api_token import ApiToken


# A tiny FastAPI app with two routes — one requiring auth, one not — to exercise
# the dependency in isolation from the rest of the project.
_app = FastAPI()


@_app.get("/public")
async def public():
    return {"ok": True}


@_app.get("/protected")
async def protected(token: ApiToken = Depends(get_current_token)):
    return {"id": token.id, "name": token.name}


@_app.get("/protected-with-scope")
async def protected_with_scope(token: ApiToken = Depends(require_scope("projects:write"))):
    return {"id": token.id, "scopes": token.scopes}


async def _override_get_db():
    yield MagicMock(spec=AsyncSession)


_app.dependency_overrides[get_db] = _override_get_db


client = TestClient(_app)


def _row_for(plain: str, scopes=None, revoked=False, expires_at=None, name="t") -> ApiToken:
    return ApiToken(
        id=99,
        name=name,
        scopes=scopes or [],
        token_hash=hash_token(plain),
        prefix="om_abcd...wxyz",
        revoked=revoked,
        expires_at=expires_at,
        last_used_at=None,
        created_by="test",
    )


class TestPublicRouteIsUnaffected:
    def test_public_route_works_without_auth(self):
        r = client.get("/public")
        assert r.status_code == 200
        assert r.json() == {"ok": True}


class TestGetCurrentToken:
    def test_missing_header_returns_401(self):
        r = client.get("/protected")
        assert r.status_code == 401
        assert "WWW-Authenticate" in r.headers

    def test_malformed_header_returns_401(self):
        r = client.get("/protected", headers={"Authorization": "Basic abc"})
        assert r.status_code == 401

    def test_valid_token_returns_200(self):
        plain, _ = generate_token()
        row = _row_for(plain, name="my-token")
        with patch("app.middleware.auth.TokenService") as MockSvc:
            instance = MockSvc.return_value
            instance.validate_token = AsyncMock(return_value=row)

            r = client.get("/protected", headers={"Authorization": f"Bearer {plain}"})
            assert r.status_code == 200
            assert r.json() == {"id": 99, "name": "my-token"}

    def test_unknown_token_returns_401(self):
        with patch("app.middleware.auth.TokenService") as MockSvc:
            instance = MockSvc.return_value
            instance.validate_token = AsyncMock(return_value=None)

            r = client.get("/protected", headers={"Authorization": "Bearer om_unknown_1700000000"})
            assert r.status_code == 401
            assert "Invalid" in r.json()["detail"]

    def test_expired_token_returns_401(self):
        # The service returns None for expired tokens, so this is the same path as unknown.
        with patch("app.middleware.auth.TokenService") as MockSvc:
            instance = MockSvc.return_value
            instance.validate_token = AsyncMock(return_value=None)

            r = client.get("/protected", headers={"Authorization": "Bearer om_whatever_1700000000"})
            assert r.status_code == 401


class TestRequireScope:
    def test_token_with_scope_passes(self):
        plain, _ = generate_token()
        row = _row_for(plain, scopes=["projects:write", "projects:read"])
        with patch("app.middleware.auth.TokenService") as MockSvc:
            instance = MockSvc.return_value
            instance.validate_token = AsyncMock(return_value=row)

            r = client.get("/protected-with-scope", headers={"Authorization": f"Bearer {plain}"})
            assert r.status_code == 200

    def test_wildcard_scope_passes(self):
        plain, _ = generate_token()
        row = _row_for(plain, scopes=["*"])
        with patch("app.middleware.auth.TokenService") as MockSvc:
            instance = MockSvc.return_value
            instance.validate_token = AsyncMock(return_value=row)

            r = client.get("/protected-with-scope", headers={"Authorization": f"Bearer {plain}"})
            assert r.status_code == 200

    def test_missing_scope_returns_403(self):
        plain, _ = generate_token()
        row = _row_for(plain, scopes=["projects:read"])
        with patch("app.middleware.auth.TokenService") as MockSvc:
            instance = MockSvc.return_value
            instance.validate_token = AsyncMock(return_value=row)

            r = client.get("/protected-with-scope", headers={"Authorization": f"Bearer {plain}"})
            assert r.status_code == 403
            assert "projects:write" in r.json()["detail"]
