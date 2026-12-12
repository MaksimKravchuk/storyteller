"""Coverage for interfaces.admin_routes_detail — all 6 detail endpoints."""

from __future__ import annotations

from operator import attrgetter
from typing import Any
from unittest.mock import AsyncMock, patch

import allure
import pytest

from tests.admin_app import admin_request

pytestmark = [
    allure.epic("Player Interfaces"),
    allure.feature("Admin detail routes"),
    pytest.mark.asyncio,
]

_HTTP_OK = 200
_HTTP_NOT_FOUND = 404
_SESSION_ID = "sess-xyz"
_NPC_ID = "npc-abc"
_BASE = "/api/sessions/{0}".format(_SESSION_ID)


def _case(story: str, title: str, request: tuple, outcome: tuple) -> Any:
    """``request`` is (path, repo method, its result); ``outcome`` is (status, body, call args, call kwargs)."""
    return pytest.param(title, request, outcome, marks=allure.story(story), id="{0} {1}".format(request[0], outcome[0]))


def _npc_payload() -> dict:
    return {"npc": {"id": _NPC_ID, "name": "Marcus"}, "memory_nodes": [], "memory_edges": []}


_REPO_ROUTES = (
    _case(
        "Knowledge",
        "/knowledge detail route returns the graph payload from repo.admin.get_knowledge_graph",
        ("/knowledge", "admin.get_knowledge_graph", {"nodes": [{"id": "n1"}], "edges": [{"from": "n1", "to": "n2"}]}),
        (_HTTP_OK, {"nodes": [{"id": "n1"}], "edges": [{"from": "n1", "to": "n2"}]}, (_SESSION_ID,), {}),
    ),
    _case(
        "NPCs",
        "/npcs detail route wraps repo.admin.get_npcs output in an npcs envelope",
        ("/npcs", "admin.get_npcs", [{"name": "Marcus"}, {"name": "Julia"}]),
        (_HTTP_OK, {"npcs": [{"name": "Marcus"}, {"name": "Julia"}]}, (_SESSION_ID,), {}),
    ),
    _case(
        "Locations",
        "/locations detail route wraps repo.admin.get_locations in a locations envelope",
        ("/locations", "admin.get_locations", [{"name": "Forum"}]),
        (_HTTP_OK, {"locations": [{"name": "Forum"}]}, (_SESSION_ID,), {}),
    ),
    _case(
        "AI calls",
        "/ai-calls without a turn query passes turn_number=None to ai_logs.get",
        ("/ai-calls", "ai_logs.get", [{"id": "log-1"}]),
        (_HTTP_OK, {"ai_calls": [{"id": "log-1"}]}, (_SESSION_ID,), {"turn_number": None}),
    ),
    _case(
        "AI calls",
        "/ai-calls?turn=3 parses the turn query param and forwards turn_number=3 to ai_logs.get",
        ("/ai-calls?turn=3", "ai_logs.get", [{"id": "log-turn-3"}]),
        (_HTTP_OK, {"ai_calls": [{"id": "log-turn-3"}]}, (_SESSION_ID,), {"turn_number": 3}),
    ),
    _case(
        "Turn events",
        "/turn-events without query params forwards all filters as None to repo.turn_events.get",
        ("/turn-events", "turn_events.get", [{"event_type": "dice_contest"}]),
        (
            _HTTP_OK,
            {"turn_events": [{"event_type": "dice_contest"}]},
            (_SESSION_ID,),
            {"turn_number": None, "npc_id": None, "event_type": None},
        ),
    ),
    _case(
        "Turn events",
        "/turn-events?turn=2&npc_id=X&event_type=T forwards each query param to repo.turn_events.get",
        ("/turn-events?turn=2&npc_id=npc-1&event_type=item_list", "turn_events.get", [{"event_type": "item_list"}]),
        (
            _HTTP_OK,
            {"turn_events": [{"event_type": "item_list"}]},
            (_SESSION_ID,),
            {"turn_number": 2, "npc_id": "npc-1", "event_type": "item_list"},
        ),
    ),
    _case(
        "NPC detail",
        "/npcs/{npc_id} returns the detail payload when the NPC exists",
        ("/npcs/{0}".format(_NPC_ID), "admin.get_npc_detail", _npc_payload()),
        (_HTTP_OK, _npc_payload(), (_SESSION_ID, _NPC_ID), {}),
    ),
    _case(
        "NPC detail",
        "/npcs/{npc_id} returns 404 when the NPC row is not found for the session",
        ("/npcs/{0}".format(_NPC_ID), "admin.get_npc_detail", None),
        (_HTTP_NOT_FOUND, {"error": "NPC not found"}, (_SESSION_ID, _NPC_ID), {}),
    ),
)

_FETCH_ROUTES = (
    pytest.param(
        "/events detail route wraps fetch_events output in an events envelope",
        "fetch_events",
        "/events",
        "events",
        [{"id": "e1", "description": "thunderstorm"}],
        marks=allure.story("Events"),
        id="events",
    ),
    pytest.param(
        "/scenes detail route wraps fetch_scenes output in a scenes envelope",
        "fetch_scenes",
        "/scenes",
        "scenes",
        [{"id": "s1"}, {"id": "s2"}],
        marks=allure.story("Scenes"),
        id="scenes",
    ),
    pytest.param(
        "/models aggregates distinct (agent, model) pairs used in the session",
        "fetch_session_models",
        "/models",
        "models",
        [
            {"agent_name": "director", "model": "gpt-5.4-mini", "calls": 42},
            {"agent_name": "narrator", "model": "claude-opus-4-6", "calls": 12},
        ],
        marks=allure.story("Session models"),
        id="models",
    ),
)


@allure.title("{title}")
@pytest.mark.parametrize(("title", "request_spec", "outcome"), _REPO_ROUTES)
async def test_repo_backed_detail_route(title: str, request_spec: tuple, outcome: tuple) -> None:
    path, repo_method, result = request_spec
    status, body, call_args, call_kwargs = outcome
    mock_repo = AsyncMock()
    method = attrgetter(repo_method)(mock_repo)
    method.return_value = result

    resp = await admin_request(mock_repo, "GET", _BASE + path)

    assert resp.status_code == status
    assert resp.json() == body
    method.assert_awaited_once_with(*call_args, **call_kwargs)


@allure.title("{title}")
@pytest.mark.parametrize(("title", "fetcher", "path", "envelope", "rows"), _FETCH_ROUTES)
async def test_fetcher_backed_detail_route(title: str, fetcher: str, path: str, envelope: str, rows: list) -> None:
    with patch("interfaces.admin_routes.{0}".format(fetcher), new=AsyncMock(return_value=rows)) as fetch_mock:
        resp = await admin_request(AsyncMock(), "GET", _BASE + path)
        fetch_mock.assert_awaited_once()

    assert resp.status_code == _HTTP_OK
    assert resp.json() == {envelope: rows}
