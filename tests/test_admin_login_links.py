"""Coverage for the admin routes that create, replace and turn off personal login links."""

from __future__ import annotations

from unittest.mock import AsyncMock

import allure
import pytest

from config import Config
from interfaces.web.auth import LOGIN_COOKIE
from tests.admin_app import admin_request

pytestmark = [
    allure.epic("Player Interfaces"),
    allure.feature("Admin login links"),
    allure.story("Login links"),
    pytest.mark.asyncio,
]

_HTTP_OK = 200
_HTTP_BAD_REQUEST = 400
_HTTP_NOT_FOUND = 404
_USERS_URL = "/api/admin/users"
_LINK_URL = f"{_USERS_URL}/a-1/login-link"


@allure.title("POST /api/admin/users normalizes the email and returns the new account's login key")
async def test_create_user_returns_login_key() -> None:
    repo = AsyncMock()
    repo.accounts.get_or_create.return_value = "a-1"
    repo.accounts.issue_login_key.return_value = "key-1"

    resp = await admin_request(repo, "POST", _USERS_URL, json={"email": " Friend@Example.COM "})

    assert resp.status_code == _HTTP_OK
    assert resp.json() == {"login_key": "key-1"}
    repo.accounts.get_or_create.assert_awaited_once_with("friend@example.com")
    repo.accounts.issue_login_key.assert_awaited_once_with("a-1")


@allure.title("POST /api/admin/users rejects an invalid email")
async def test_create_user_rejects_invalid_email() -> None:
    repo = AsyncMock()

    resp = await admin_request(repo, "POST", _USERS_URL, json={"email": "not-an-email"})

    assert resp.status_code == _HTTP_BAD_REQUEST
    assert resp.json() == {"error": "Valid email is required"}
    repo.accounts.get_or_create.assert_not_awaited()


@allure.title("{method} login-link changes the account's link")
@pytest.mark.parametrize(("method", "expected"), [("POST", {"login_key": "key-2"}), ("DELETE", {"revoked": True})])
async def test_login_link_replace_and_revoke(method: str, expected: dict[str, object]) -> None:
    repo = AsyncMock()
    repo.accounts.issue_login_key.return_value = "key-2"
    repo.accounts.revoke_login_key.return_value = True

    resp = await admin_request(repo, method, _LINK_URL)

    assert resp.status_code == _HTTP_OK
    assert resp.json() == expected


@allure.title("{method} login-link answers 404 for an unknown account")
@pytest.mark.parametrize("method", ["POST", "DELETE"])
async def test_login_link_unknown_account(method: str) -> None:
    repo = AsyncMock()
    repo.accounts.issue_login_key.return_value = None
    repo.accounts.revoke_login_key.return_value = False

    assert (await admin_request(repo, method, _LINK_URL)).status_code == _HTTP_NOT_FOUND


@allure.title("Replacing a link through {url} keeps the admin signed in only when the account is their own: {own}")
@pytest.mark.parametrize("url", [_USERS_URL, _LINK_URL])
@pytest.mark.parametrize("own", [True, False])
async def test_own_new_link_keeps_admin_signed_in(url: str, own: bool) -> None:
    """The old cookie dies with the old link; without a new one the admin is locked out before seeing the link."""
    repo = AsyncMock()
    repo.accounts.get_by_login_key.return_value = {
        "id": "a-1" if own else "a-2",
        "email": "max@example.com",
        "plan": "admin",
        "is_admin": True,
        "mature_content": False,
    }
    repo.accounts.get_or_create.return_value = "a-1"
    repo.accounts.issue_login_key.return_value = "key-2"

    resp = await admin_request(
        repo,
        "POST",
        url,
        Config(beta_auth_required=True),
        json={"email": "max@example.com"},
        headers={"Cookie": f"{LOGIN_COOKIE}=key-1"},
    )

    assert resp.json()["login_key"] == "key-2"
    assert resp.cookies.get(LOGIN_COOKIE) == ("key-2" if own else None)
