"""Tests for /api/v1/tokens admin endpoints."""

import pytest
from unittest.mock import AsyncMock, MagicMock, patch
from fastapi.testclient import TestClient

from app.main import app
from app.core.database import get_db
from app.models.api_token import ApiToken
from app.services.token_service import TokenCreateResult


client = TestClient(app)


async def override_get_db():
    """Override DB dependency for testing."""
    mock_session = MagicMock()
    yield mock_session


app.dependency_overrides[get_db] = override_get_db


class TestCreateTokenEndpoint:
    def test_create_token_returns_201_with_plain_token(self):
        with patch("app.api.v1.tokens.TokenService") as MockSvc:
            instance = MockSvc.return_value
            row = ApiToken(
                id=42,
                name="my-token",
                scopes=["projects:read"],
                token_hash="$2b$12$...",
                prefix="om_abcd...wxyz",
                revoked=False,
                expires_at=None,
                last_used_at=None,
                created_by="admin",
            )
            result = TokenCreateResult(row=row, plain_token="om_ABCD" + "X" * 28 + "_1700000000")
            instance.create_token = AsyncMock(return_value=result)

            response = client.post(
                "/api/v1/tokens",
                json={"name": "my-token", "scopes": ["projects:read"]},
            )

            assert response.status_code == 201
            data = response.json()
            assert data["id"] == 42
            assert data["name"] == "my-token"
            assert data["token"].startswith("om_")
            instance.create_token.assert_awaited_once()

    def test_create_token_rejects_blank_name_via_pydantic(self):
        response = client.post("/api/v1/tokens", json={"name": ""})
        assert response.status_code == 422

    def test_create_token_returns_400_on_service_error(self):
        with patch("app.api.v1.tokens.TokenService") as MockSvc:
            instance = MockSvc.return_value
            from app.services.token_service import TokenError
            instance.create_token = AsyncMock(side_effect=TokenError("bad name"))

            response = client.post("/api/v1/tokens", json={"name": "x"})
            assert response.status_code == 400
            assert "bad name" in response.json()["detail"]


class TestListTokensEndpoint:
    def test_list_returns_metadata_only(self):
        rows = [
            ApiToken(
                id=1, name="t1", scopes=[], token_hash="h1", prefix="om_abcd...wxyz",
                revoked=False, expires_at=None, last_used_at=None, created_by=None,
            ),
            ApiToken(
                id=2, name="t2", scopes=["x"], token_hash="h2", prefix="om_qwer...asdf",
                revoked=True, expires_at=1700000000, last_used_at=1710000000, created_by="admin",
            ),
        ]
        with patch("app.api.v1.tokens.TokenService") as MockSvc:
            instance = MockSvc.return_value
            instance.list_tokens = AsyncMock(return_value=rows)

            response = client.get("/api/v1/tokens")
            assert response.status_code == 200
            data = response.json()
            assert len(data) == 2
            # Verify the response shape does NOT include plain token or hash
            assert "token" not in data[0]
            assert "token_hash" not in data[0]
            assert "plain_token" not in data[0]
            # But it does include the public metadata
            assert data[0]["prefix"] == "om_abcd...wxyz"
            assert data[1]["revoked"] is True

    def test_list_passes_include_revoked_flag(self):
        with patch("app.api.v1.tokens.TokenService") as MockSvc:
            instance = MockSvc.return_value
            instance.list_tokens = AsyncMock(return_value=[])

            client.get("/api/v1/tokens?include_revoked=true")
            kwargs = instance.list_tokens.await_args[1]
            assert kwargs["include_revoked"] is True


class TestRevokeTokenEndpoint:
    def test_revoke_returns_204(self):
        with patch("app.api.v1.tokens.TokenService") as MockSvc:
            instance = MockSvc.return_value
            instance.revoke_token = AsyncMock(return_value=True)

            response = client.delete("/api/v1/tokens/5")
            assert response.status_code == 204

    def test_revoke_returns_404_when_missing(self):
        with patch("app.api.v1.tokens.TokenService") as MockSvc:
            instance = MockSvc.return_value
            instance.revoke_token = AsyncMock(return_value=False)

            response = client.delete("/api/v1/tokens/999")
            assert response.status_code == 404
