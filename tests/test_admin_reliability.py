"""Tests for the admin reliability dashboard route and aggregation helper."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import allure
import pytest

from tests.admin_app import admin_request

pytestmark = [
    allure.epic("Player Interfaces"),
    allure.feature("Admin reliability dashboard"),
    pytest.mark.asyncio,
]

_HTTP_OK = 200
_HTTP_BAD_REQUEST = 400
_BASE_URL = "/api/admin/reliability"


async def _reliability_request(mock_repo: AsyncMock, window: str = "24h") -> tuple[int, Any]:
    resp = await admin_request(mock_repo, "GET", "{0}?window={1}".format(_BASE_URL, window))
    return resp.status_code, resp.json()


@allure.story("Reliability route")
@allure.title("GET /api/admin/reliability returns 200 with window and rows")
async def test_reliability_route_returns_rows() -> None:
    """Route returns {window, rows} envelope from the aggregation helper."""
    seeded_rows = [
        {"agent": "Narrator", "event_type": "silent_fallback", "total": 3},
        {"agent": "Director", "event_type": "validation_retry", "total": 1},
    ]
    mock_repo = AsyncMock()

    with patch(
        "interfaces.admin_routes_beta.reliability_aggregates",
        new=AsyncMock(return_value=seeded_rows),
    ) as agg_mock:
        status, body = await _reliability_request(mock_repo, window="7d")
        agg_mock.assert_awaited_once()
        assert agg_mock.call_args.kwargs.get("window") == "7d"

    assert status == _HTTP_OK
    assert body["window"] == "7d"
    assert body["rows"] == seeded_rows


@allure.story("Reliability route")
@allure.title("GET /api/admin/reliability with unknown window returns 400")
async def test_reliability_route_rejects_unknown_window() -> None:
    """Unknown window value returns 400 with error message."""
    mock_repo = AsyncMock()
    status, body = await _reliability_request(mock_repo, window="99y")
    assert status == _HTTP_BAD_REQUEST
    assert "window" in body.get("error", "")


@allure.story("Reliability route")
@allure.title("GET /api/admin/reliability with no snapshots returns empty rows")
async def test_reliability_route_empty_rows() -> None:
    """When no snapshots exist the rows list is empty."""
    mock_repo = AsyncMock()

    with patch(
        "interfaces.admin_routes_beta.reliability_aggregates",
        new=AsyncMock(return_value=[]),
    ):
        status, body = await _reliability_request(mock_repo, window="24h")

    assert status == _HTTP_OK
    assert body["rows"] == []


@allure.story("Reliability aggregation")
@allure.title("reliability_aggregates computes the since cutoff for window {window}")
@pytest.mark.parametrize(
    ("window", "span"),
    [
        pytest.param("7d", timedelta(days=7), id="filters by the correct time window"),
        pytest.param("bogus", timedelta(hours=24), id="falls back to 24h for unknown window strings"),
    ],
)
async def test_reliability_aggregates_window_cutoff(window: str, span: timedelta) -> None:
    """The helper passes a UTC ``since`` timestamp within the window; unknown windows fall back to 24h."""
    from db.repo_admin import reliability_aggregates

    mock_session = AsyncMock()
    mock_result = MagicMock()
    mock_result.mappings.return_value = []
    mock_session.execute.return_value = mock_result

    before = datetime.now(tz=timezone.utc)
    await reliability_aggregates(mock_session, window=window)
    after = datetime.now(tz=timezone.utc)

    mock_session.execute.assert_awaited_once()
    bind_params: dict[str, Any] = mock_session.execute.call_args.args[1]
    since: datetime = bind_params["since"]

    expected_min = before - span - timedelta(seconds=1)
    expected_max = after - span + timedelta(seconds=1)
    assert expected_min < since < expected_max
