"""Coverage for admin beta invite management routes."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import allure
import pytest

from tests.admin_app import admin_client, make_admin_app, patched_admin_db

pytestmark = [
    allure.epic("Player Interfaces"),
    allure.feature("Admin beta invite routes"),
    pytest.mark.asyncio,
    allure.story("Beta invites"),
]

_HTTP_OK = 200
_HTTP_BAD_REQUEST = 400
_INVITES_URL = "/api/admin/beta/invites"


async def _invites_request(mock_store: AsyncMock, method: str, **kwargs: Any) -> tuple[Any, MagicMock, AsyncMock]:
    """Send one invites request with ``BetaInviteStore`` patched; return the response, ``get_db`` and its session."""
    async with admin_client(make_admin_app()) as client:
        with (
            patch("interfaces.admin_routes_beta.BetaInviteStore", return_value=mock_store),
            patched_admin_db(AsyncMock()) as mock_get_db,
        ):
            resp = await client.request(method, _INVITES_URL, **kwargs)
            return resp, mock_get_db, mock_get_db.return_value.__aenter__.return_value


@allure.title("GET /api/admin/beta/invites returns invites from the repository: {case}")
@pytest.mark.parametrize(
    ("case", "invites"),
    [
        pytest.param("envelope", [{"email": "tester@example.com", "status": "invited"}], id="envelope"),
        pytest.param(
            "preserves the account_id field on each row",
            [
                {
                    "email": "tester@example.com",
                    "status": "invited",
                    "account_id": "22222222-2222-2222-2222-222222222222",
                },
            ],
            id="account_id",
        ),
    ],
)
async def test_admin_beta_invites_returns_invites(case: str, invites: list[dict]) -> None:
    mock_store = AsyncMock()
    mock_store.list_invites.return_value = invites

    resp, mock_get_db, db_session = await _invites_request(mock_store, "GET")

    assert resp.status_code == _HTTP_OK
    assert resp.json() == {"invites": invites}
    mock_store.list_invites.assert_awaited_once_with()
    assert mock_get_db.called
    assert db_session.commit.await_count == 0


@allure.title("POST /api/admin/beta/invites normalizes and commits invite")
async def test_admin_beta_invites_post_normalizes_and_commits() -> None:
    invite = {"email": "tester@example.com", "status": "invited"}
    mock_store = AsyncMock()
    mock_store.upsert_invite.return_value = invite

    resp, _, db_session = await _invites_request(mock_store, "POST", json={"email": " Tester@Example.COM "})

    assert resp.status_code == _HTTP_OK
    assert resp.json() == {"invite": invite}
    mock_store.upsert_invite.assert_awaited_once_with("tester@example.com")
    db_session.commit.assert_awaited_once_with()


@allure.title("POST /api/admin/beta/invites rejects invalid email")
async def test_admin_beta_invites_post_rejects_invalid_email() -> None:
    mock_store = AsyncMock()

    resp, mock_get_db, _ = await _invites_request(mock_store, "POST", json={"email": "not-an-email"})

    assert resp.status_code == _HTTP_BAD_REQUEST
    assert resp.json() == {"error": "Valid email is required"}
    mock_store.upsert_invite.assert_not_awaited()
    assert not mock_get_db.called
