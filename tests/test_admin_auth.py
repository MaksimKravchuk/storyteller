"""Tests for admin account-role authentication and the Fly boot guard."""

from __future__ import annotations

from collections.abc import Iterator
from typing import Any
from unittest.mock import AsyncMock, patch

import allure
import pytest

import run_server
from config import Config
from interfaces.web.auth import SupabaseClaims
from tests.admin_app import admin_client, patched_admin_db
from tests.admin_app import make_admin_app as _make_app

_API_SESSIONS = "/api/sessions"
_HTTP_OK = 200
_HTTP_UNAUTHORIZED = 401
_HTTP_FORBIDDEN = 403
_BEARER_TOKEN = "Bearer valid.jwt"
_CLAIMS = SupabaseClaims(sub="user-1", email="max@example.com")

pytestmark = [allure.epic("Player Interfaces")]


@pytest.fixture
def auth_cfg() -> Config:
    return Config(
        beta_auth_required=True,
        supabase_url="https://example.supabase.co",
        supabase_publishable_key="sb_publishable_test_key",
        supabase_jwks_url="https://example.supabase.co/auth/v1/.well-known/jwks.json",
    )


@pytest.fixture
def mock_repo() -> Iterator[AsyncMock]:
    repo = AsyncMock()
    repo.admin.list_sessions.return_value = []
    with patched_admin_db(repo):
        yield repo


async def _get_sessions(cfg: Config, verify: AsyncMock | None = None) -> int:
    with patch("interfaces.admin.auth.verify_supabase_token", verify or AsyncMock(return_value=_CLAIMS)):
        async with admin_client(_make_app(cfg)) as client:
            resp = await client.get(_API_SESSIONS, headers={"Authorization": _BEARER_TOKEN})
            return resp.status_code


@allure.feature("Admin authentication")
@pytest.mark.asyncio
class TestAdminRoleGate:
    """Admin API requests need a verified token for an account with the admin role."""

    @allure.story("Admin role required")
    @allure.title("Admin API returns 401 when no session token is sent")
    async def test_rejects_missing_auth(self, auth_cfg: Config) -> None:
        async with admin_client(_make_app(auth_cfg)) as client:
            resp = await client.get(_API_SESSIONS)
            assert resp.status_code == _HTTP_UNAUTHORIZED
            assert resp.json() == {"detail": "Unauthorized"}

    @allure.story("Admin role required")
    @allure.title("Admin API returns 401 when the Supabase token fails verification")
    async def test_rejects_invalid_token(self, auth_cfg: Config) -> None:
        assert await _get_sessions(auth_cfg, AsyncMock(side_effect=ValueError("bad"))) == _HTTP_UNAUTHORIZED

    @allure.story("Admin role required")
    @allure.title("Admin API returns 403 for a signed-in account without the admin role, or with no account yet")
    @pytest.mark.parametrize("account", [{"is_admin": False}, None])
    async def test_rejects_non_admin(
        self, auth_cfg: Config, mock_repo: AsyncMock, account: dict[str, Any] | None
    ) -> None:
        mock_repo.accounts.get_by_supabase_user_id.return_value = account
        assert await _get_sessions(auth_cfg) == _HTTP_FORBIDDEN
        mock_repo.accounts.get_by_supabase_user_id.assert_awaited_with(_CLAIMS.sub)

    @allure.story("Admin role accepted")
    @allure.title("Admin API lets an account with the admin role through")
    async def test_allows_admin(self, auth_cfg: Config, mock_repo: AsyncMock) -> None:
        mock_repo.accounts.get_by_supabase_user_id.return_value = {"is_admin": True}
        assert await _get_sessions(auth_cfg) == _HTTP_OK


@allure.feature("Admin dashboard")
@allure.story("Admin auth")
class TestFlyBootGuard:
    """The deployed admin server never boots without account-role auth."""

    @allure.title("On Fly, disabled beta auth aborts startup instead of serving an open admin API")
    def test_fly_requires_beta_auth(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("FLY_APP_NAME", "storyteller-quest")
        with pytest.raises(SystemExit):
            run_server.require_admin_auth_on_fly(Config(beta_auth_required=False))

    @allure.title("On Fly, enabled beta auth boots; local runs boot without auth")
    def test_admin_auth_guard_allows_boot(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("FLY_APP_NAME", "storyteller-quest")
        run_server.require_admin_auth_on_fly(Config(beta_auth_required=True))
        monkeypatch.delenv("FLY_APP_NAME")
        run_server.require_admin_auth_on_fly(Config(beta_auth_required=False))
