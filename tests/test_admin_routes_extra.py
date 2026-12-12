"""Extra coverage for interfaces.admin_routes — dashboard 404, session detail, conversation."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, patch

import allure
import pytest

from tests.admin_app import admin_client, admin_request, make_admin_app as _make_app

pytestmark = [
    allure.epic("Player Interfaces"),
    allure.feature("Admin dashboard routes"),
    pytest.mark.asyncio,
]

_HTTP_OK = 200
_HTTP_NOT_FOUND = 404
_SESSION_ID = "sess-123"
_DETAIL_URL = "/api/sessions/{0}".format(_SESSION_ID)
_CONVO_URL = "/api/sessions/{0}/conversation".format(_SESSION_ID)


def _case(story: str, title: str, request: tuple, outcome: tuple) -> Any:
    """``request`` is (url, repo.admin method, its result); ``outcome`` is (status, body, awaited-with session id)."""
    return pytest.param(title, request, outcome, marks=allure.story(story), id=title)


def _owned_session() -> dict:
    return {
        "id": _SESSION_ID,
        "web_player_id": "11111111-1111-1111-1111-111111111111",
        "state": "playing",
        "account_id": "11111111-1111-1111-1111-111111111111",
        "account_email": "owner@example.com",
    }


def _detail_with_account() -> dict:
    return {
        "session": {"id": _SESSION_ID, "account_id": "abc", "account_email": "owner@example.com"},
        "game_state": None,
    }


def _conversation_log() -> list[dict]:
    return [{"role": "player", "text": "Hello"}, {"role": "npc", "text": "Greetings"}]


_REPO_ROUTES = (
    _case(
        "Session detail",
        "session_detail route returns the repository payload when the session exists",
        (_DETAIL_URL, "get_session_detail", {"id": _SESSION_ID, "language": "English", "turn_count": 7}),
        (_HTTP_OK, {"id": _SESSION_ID, "language": "English", "turn_count": 7}, True),
    ),
    _case(
        "Session detail",
        "session_detail route returns 404 when the repository reports no matching session",
        (_DETAIL_URL, "get_session_detail", None),
        (_HTTP_NOT_FOUND, {"error": "Session not found"}, True),
    ),
    _case(
        "List sessions",
        "list_sessions route surfaces account_email and account_id from the repository payload",
        ("/api/sessions", "list_sessions", [_owned_session()]),
        (_HTTP_OK, {"sessions": [_owned_session()]}, False),
    ),
    _case(
        "List sessions",
        "list_sessions route serializes orphan rows with null account fields",
        ("/api/sessions", "list_sessions", [{"id": _SESSION_ID, "account_id": None, "account_email": None}]),
        (_HTTP_OK, {"sessions": [{"id": _SESSION_ID, "account_id": None, "account_email": None}]}, False),
    ),
    _case(
        "Session detail",
        "session_detail route surfaces account_email inside the session sub-dict",
        (_DETAIL_URL, "get_session_detail", _detail_with_account()),
        (_HTTP_OK, _detail_with_account(), True),
    ),
    _case(
        "Conversation log",
        "conversation route wraps the repository log list in a log envelope",
        (_CONVO_URL, "get_conversation_log", _conversation_log()),
        (_HTTP_OK, {"log": _conversation_log()}, True),
    ),
)


@allure.story("Dashboard HTML")
@allure.title("dashboard route returns 404 when the admin_dashboard.html asset is missing from disk")
async def test_dashboard_returns_404_when_html_missing() -> None:
    """If _DASHBOARD_HTML.exists() is False, dashboard responds with 404."""
    with patch("interfaces.admin._DASHBOARD_HTML") as dash_html:
        dash_html.exists.return_value = False
        async with admin_client(_make_app()) as client:
            resp = await client.get("/")
            status = resp.status_code
            body = resp.text
        assert status == _HTTP_NOT_FOUND
        assert "not found" in body.lower()


@allure.title("{title}")
@pytest.mark.parametrize(("title", "request_spec", "outcome"), _REPO_ROUTES)
async def test_admin_session_route(title: str, request_spec: tuple, outcome: tuple) -> None:
    url, repo_method, result = request_spec
    status, body, awaited_with_session = outcome
    mock_repo = AsyncMock()
    getattr(mock_repo.admin, repo_method).return_value = result

    resp = await admin_request(mock_repo, "GET", url)

    assert resp.status_code == status
    assert resp.json() == body
    if awaited_with_session:
        getattr(mock_repo.admin, repo_method).assert_awaited_once_with(_SESSION_ID)
