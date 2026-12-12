"""Tests for the admin router auth dependency — no-auth and dashboard tests."""

from __future__ import annotations

from datetime import date
from unittest.mock import AsyncMock, MagicMock, patch

import allure
import httpx
import pytest
from fastapi import FastAPI

from config import Config
from interfaces.web import deps
from interfaces.web.app import create_app
from tests.admin_app import admin_client, make_admin_app

pytestmark = [allure.epic("Player Interfaces"), allure.feature("Admin dashboard")]

_API_SESSIONS = "/api/sessions"
_HTTP_OK = 200
_HTTP_UNAUTHORIZED = 401


def _make_app(cfg=None) -> FastAPI:
    return make_admin_app(cfg or MagicMock())


@allure.story("No-auth mode")
@allure.title("Admin API requests pass through the auth middleware when beta auth is disabled")
@pytest.mark.asyncio
async def test_middleware_no_token_allows_api() -> None:
    """Without beta auth (local dev), all API requests pass through."""
    async with admin_client(_make_app()) as client:
        mock_repo = AsyncMock()
        mock_repo.admin.list_sessions.return_value = []
        with (
            patch("interfaces.admin_route_helpers.get_db") as mock_get_db,
            patch("interfaces.admin_route_helpers.GameRepository", return_value=mock_repo),
        ):
            mock_get_db.return_value.__aenter__ = AsyncMock(return_value=AsyncMock())
            mock_get_db.return_value.__aexit__ = AsyncMock(return_value=False)
            resp = await client.get(_API_SESSIONS)
            assert resp.status_code == _HTTP_OK


@allure.story("No-auth mode")
@allure.title("Non-API dashboard routes bypass the admin check even when beta auth is enabled")
@pytest.mark.asyncio
async def test_middleware_does_not_block_dashboard() -> None:
    """Non-/api/ routes are not subject to the admin check."""
    async with admin_client(_make_app(Config(beta_auth_required=True))) as client:
        resp = await client.get("/")
        assert resp.status_code not in {_HTTP_UNAUTHORIZED, 403}


def _client(cfg: Config) -> httpx.AsyncClient:
    app = create_app()
    app.dependency_overrides[deps.get_cfg] = MagicMock(return_value=cfg)
    app.dependency_overrides[deps.get_session_factory] = MagicMock(return_value=MagicMock())
    return httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")


@allure.story("Mounting")
@allure.title("The player app serves the admin dashboard at /admin and /admin/")
@pytest.mark.asyncio
@pytest.mark.parametrize("path", ["/admin", "/admin/"])
async def test_dashboard_is_served_by_player_app(path: str) -> None:
    async with _client(Config(beta_auth_required=True)) as client:
        resp = await client.get(path)
    assert resp.status_code == _HTTP_OK
    assert "text/html" in resp.headers["content-type"]


@allure.story("Mounting")
@allure.title("Admin /api/* is gated by auth in the player app, while the player /healthz stays open")
@pytest.mark.asyncio
async def test_admin_api_gated_in_player_app() -> None:
    async with _client(Config(beta_auth_required=True)) as client:
        assert (await client.get("/admin/api/sessions")).status_code == _HTTP_UNAUTHORIZED
        assert (await client.get("/healthz")).status_code == _HTTP_OK


@allure.story("Cost telemetry")
@allure.title("Admin beta cost summary returns computed costs without prompt material")
@pytest.mark.asyncio
async def test_admin_beta_cost_summary_redacts_prompt_material() -> None:
    app = make_admin_app(Config())
    mock_repo = AsyncMock()
    mock_repo.ai_logs.usage_summary.return_value = [
        {
            "user_id": "user-1",
            "session_id": "session-1",
            "game_state_id": "game-1",
            "utc_day": date(2026, 5, 24),
            "model": "gpt-5.4-mini",
            "prompt_tokens": 1_000_000,
            "completion_tokens": 500_000,
            "call_count": 1,
            "missing_usage_count": 0,
            "started_at": None,
            "ended_at": None,
            "system_prompt": "prompt must not appear",
            "messages": [{"content": "secret"}],
            "response_content": "response must not appear",
        },
    ]

    async with admin_client(app) as client:
        with (
            patch("interfaces.admin_route_helpers.get_db") as mock_get_db,
            patch("interfaces.admin_route_helpers.GameRepository", return_value=mock_repo),
        ):
            mock_get_db.return_value.__aenter__ = AsyncMock(return_value=AsyncMock())
            mock_get_db.return_value.__aexit__ = AsyncMock(return_value=False)
            response = await client.get("/api/admin/beta/cost-summary")
            payload = response.json()

    rendered = repr(payload)

    assert response.status_code == 200
    assert payload["total"]["estimated_cost_usd"] == "3.000000"
    assert "system_prompt" not in rendered
    assert "messages" not in rendered
    assert "response_content" not in rendered
    assert "secret" not in rendered


@allure.story("Cost telemetry")
@allure.title("Admin beta cost summary rejects invalid date filters")
@pytest.mark.asyncio
async def test_admin_beta_cost_summary_rejects_invalid_datetime() -> None:
    app = make_admin_app(Config())

    async with admin_client(app) as client:
        response = await client.get("/api/admin/beta/cost-summary?start_at=not-a-date")
        payload = response.json()

    assert response.status_code == 400
    assert payload == {"error": "Invalid ISO datetime query parameter"}
