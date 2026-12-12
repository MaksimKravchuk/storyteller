"""Coverage for admin user management routes."""

from __future__ import annotations

from unittest.mock import AsyncMock

import allure
import pytest

from tests.admin_app import admin_request

pytestmark = [
    allure.epic("Player Interfaces"),
    allure.feature("Admin user management routes"),
    pytest.mark.asyncio,
]

_HTTP_OK = 200
_HTTP_NOT_FOUND = 404
_USER_ID = "00000000-0000-0000-0000-000000000001"
_DETAIL_URL = "/api/admin/users/{0}".format(_USER_ID)


@allure.story("User list")
@allure.title("/api/admin/users{query} returns users and forwards email_query={email_query} to the repository")
@pytest.mark.parametrize(
    ("query", "users", "email_query"),
    [
        pytest.param("", [{"id": _USER_ID, "email": "player@example.com", "session_count": 2}], None, id="all"),
        pytest.param("?email_query=foo", [], "foo", id="email_query"),
    ],
)
async def test_admin_users_list(query: str, users: list[dict], email_query: str | None) -> None:
    mock_repo = AsyncMock()
    mock_repo.admin.list_users.return_value = users

    resp = await admin_request(mock_repo, "GET", "/api/admin/users{0}".format(query))

    assert resp.status_code == _HTTP_OK
    assert resp.json() == {"users": users}
    mock_repo.admin.list_users.assert_awaited_once_with(email_query=email_query)


@allure.story("User detail")
@allure.title("/api/admin/users/{{id}} returns the repository payload with its {section} section")
@pytest.mark.parametrize(
    ("section", "payload"),
    [
        pytest.param(
            "invites",
            {
                "account": {"id": _USER_ID, "email": "player@example.com"},
                "usage": {"call_count": 0, "total_tokens": 0},
                "sessions": [],
                "invites": [{"email": "player@example.com", "status": "accepted"}],
                "feedback": [],
            },
            id="invites",
        ),
        pytest.param(
            "feedback",
            {
                "account": {"id": _USER_ID, "email": "player@example.com"},
                "usage": {"call_count": 0, "total_tokens": 0},
                "sessions": [],
                "invites": [],
                "feedback": [{"id": "fb1", "category": "bug", "message": "issue"}],
            },
            id="feedback",
        ),
        pytest.param(
            "usage and sessions",
            {
                "account": {"id": _USER_ID, "email": "player@example.com"},
                "usage": {"call_count": 1, "total_tokens": 42},
                "sessions": [{"id": "session-1", "turn_count": 3}],
            },
            id="usage_and_sessions",
        ),
    ],
)
async def test_admin_user_detail_returns_repository_payload(section: str, payload: dict) -> None:
    mock_repo = AsyncMock()
    mock_repo.admin.get_user_detail.return_value = payload

    resp = await admin_request(mock_repo, "GET", _DETAIL_URL)

    assert resp.status_code == _HTTP_OK
    assert resp.json() == payload
    mock_repo.admin.get_user_detail.assert_awaited_once_with(_USER_ID)


@allure.story("User detail")
@allure.title("/api/admin/users/{id} returns 404 for an unknown user")
async def test_admin_user_detail_returns_404_when_unknown() -> None:
    mock_repo = AsyncMock()
    mock_repo.admin.get_user_detail.return_value = None

    resp = await admin_request(mock_repo, "GET", _DETAIL_URL)

    assert resp.status_code == _HTTP_NOT_FOUND
    assert resp.json() == {"error": "User not found"}
