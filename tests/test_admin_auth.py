"""Tests for admin account-role authentication and the Fly boot guard."""

from __future__ import annotations

from typing import Any, ClassVar
from unittest.mock import AsyncMock

import allure
import pytest

import run_server
from config import Config
from interfaces.web.auth import LOGIN_COOKIE
from tests.admin_app import admin_request

_API_SESSIONS = "/api/sessions"
_HTTP_OK = 200
_HTTP_UNAUTHORIZED = 401
_HTTP_FORBIDDEN = 403

pytestmark = [allure.epic("Player Interfaces")]


def _repo(account: dict[str, Any] | None) -> AsyncMock:
    repo = AsyncMock()
    repo.admin.list_sessions.return_value = []
    repo.accounts.get_by_login_key.return_value = account
    return repo


def _account(is_admin: bool) -> dict[str, Any]:
    return {"id": "a-1", "email": "max@example.com", "plan": "admin", "is_admin": is_admin, "mature_content": False}


async def _get_sessions(repo: AsyncMock, headers: dict[str, str] | None = None) -> int:
    response = await admin_request(repo, "GET", _API_SESSIONS, Config(beta_auth_required=True), headers=headers)
    return response.status_code


@allure.feature("Admin authentication")
@pytest.mark.asyncio
class TestAdminRoleGate:
    """Admin API requests need the login cookie of an account with the admin role."""

    _COOKIE: ClassVar = {"Cookie": f"{LOGIN_COOKIE}=key-1"}

    @allure.story("Admin role required")
    @allure.title("Admin API returns 401 without a login cookie")
    async def test_rejects_missing_auth(self) -> None:
        assert await _get_sessions(_repo(_account(is_admin=True))) == _HTTP_UNAUTHORIZED

    @allure.story("Admin role required")
    @allure.title("Admin API returns 401 for an unknown or revoked login key")
    async def test_rejects_unknown_key(self) -> None:
        assert await _get_sessions(_repo(None), self._COOKIE) == _HTTP_UNAUTHORIZED

    @allure.story("Admin role required")
    @allure.title("Admin API returns 403 for a signed-in account without the admin role")
    async def test_rejects_non_admin(self) -> None:
        assert await _get_sessions(_repo(_account(is_admin=False)), self._COOKIE) == _HTTP_FORBIDDEN

    @allure.story("Admin role accepted")
    @allure.title("Admin API lets an account with the admin role through")
    async def test_allows_admin(self) -> None:
        repo = _repo(_account(is_admin=True))
        assert await _get_sessions(repo, self._COOKIE) == _HTTP_OK
        repo.accounts.get_by_login_key.assert_awaited_once_with("key-1")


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
