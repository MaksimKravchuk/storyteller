"""Route handlers for the admin dashboard API: sessions, users, and per-session detail."""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Any

from fastapi import Request

from db.repo_admin import fetch_events, fetch_scenes
from db.repo_admin_models import fetch_session_models
from interfaces import admin_route_helpers as helpers

_HTTP_NOT_FOUND = 404
_SessionFetch = Callable[[Any, str], Awaitable[Any]]


async def _fetch(request: Request, fetch: _SessionFetch) -> Any:
    """Run ``fetch(admin_repo, session_id)`` for the request's ``{id}`` path param on a fresh repo."""
    async with helpers.session_scope(request) as (session_id, repo):
        return await fetch(repo.admin, session_id)


async def list_sessions(request: Request) -> dict[str, Any]:
    """Return a paginated list of game sessions, optionally filtered by player."""
    query = request.query_params
    async with helpers.open_repo(request) as repo:
        sessions = await repo.admin.list_sessions(
            limit=int(query.get("limit", "50")),
            offset=int(query.get("offset", "0")),
            web_player_id=query.get("web_player_id") or None,
            search=query.get("search") or None,
        )
    return {"sessions": sessions}


async def list_users(request: Request) -> dict[str, Any]:
    """Return all user accounts with admin-facing aggregate counts."""
    email_query = request.query_params.get("email_query") or None
    async with helpers.open_repo(request) as repo:
        users = await repo.admin.list_users(email_query=email_query)
    return {"users": users}


async def user_detail(request: Request) -> Any:
    """Return account metadata, usage totals, and sessions for one user."""
    async with helpers.open_repo(request) as repo:
        detail = await repo.admin.get_user_detail(request.path_params["id"])
    return detail or helpers.error_response("User not found", _HTTP_NOT_FOUND)


async def session_detail(request: Request) -> Any:
    """Return details for a single session."""
    detail = await _fetch(request, lambda admin, session_id: admin.get_session_detail(session_id))
    return detail or helpers.error_response("Session not found", _HTTP_NOT_FOUND)


async def conversation(request: Request) -> dict[str, Any]:
    """Return the conversation log for a session."""
    log = await _fetch(request, lambda admin, session_id: admin.get_conversation_log(session_id))
    return {"log": log}


async def knowledge(request: Request) -> Any:
    """Return the knowledge graph for a session."""
    return await _fetch(request, lambda admin, session_id: admin.get_knowledge_graph(session_id))


async def events(request: Request) -> dict[str, Any]:
    """Return events for a session."""
    fetched = await _fetch(request, lambda admin, session_id: fetch_events(admin.session, session_id))
    return {"events": fetched}


async def npcs(request: Request) -> dict[str, Any]:
    """Return NPCs for a session."""
    fetched = await _fetch(request, lambda admin, session_id: admin.get_npcs(session_id))
    return {"npcs": fetched}


async def npc_detail(request: Request) -> Any:
    """Return one NPC's full row plus its memory graph subset."""
    npc_id = request.path_params["npc_id"]
    detail = await _fetch(request, lambda admin, session_id: admin.get_npc_detail(session_id, npc_id))
    return helpers.error_response("NPC not found", _HTTP_NOT_FOUND) if detail is None else detail


async def locations(request: Request) -> dict[str, Any]:
    """Return locations for a session."""
    fetched = await _fetch(request, lambda admin, session_id: admin.get_locations(session_id))
    return {"locations": fetched}


async def scenes(request: Request) -> dict[str, Any]:
    """Return all scenes (including historical) for a session."""
    fetched = await _fetch(request, lambda admin, session_id: fetch_scenes(admin.session, session_id))
    return {"scenes": fetched}


async def session_models(request: Request) -> dict[str, Any]:
    """Return distinct (agent_name, model, calls) used in this session."""
    fetched = await _fetch(request, lambda admin, session_id: fetch_session_models(admin.session, session_id))
    return {"models": fetched}


async def ai_calls(request: Request) -> dict[str, Any]:
    """Return AI call logs for a session."""
    turn_number = helpers.optional_int_param(request, "turn")
    async with helpers.session_scope(request) as (session_id, repo):
        logs = await repo.ai_logs.get(session_id, turn_number=turn_number)
    return {"ai_calls": logs}


async def turn_events(request: Request) -> dict[str, Any]:
    """Return structured turn events (dice / items / ...) for a session."""
    query = request.query_params
    turn_number = helpers.optional_int_param(request, "turn")
    async with helpers.session_scope(request) as (session_id, repo):
        fetched = await repo.turn_events.get(
            session_id,
            turn_number=turn_number,
            npc_id=query.get("npc_id") or None,
            event_type=query.get("event_type") or None,
        )
    return {"turn_events": fetched}
