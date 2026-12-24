"""Admin read-only query helpers for GameRepository.

Reliability snapshots piggyback on the ``turn_events.payload`` JSONB column (ADR-0002).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta
from functools import partial
from typing import Any

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from db import repo_admin_helpers as helpers
from db import repo_admin_users
from db import tables as tbl
from db.repo_loader import rows_for_game_state

_COL_ID = "id"
_DAYS_IN_MONTH = 30
_ONE_DAY = timedelta(hours=24)
_ONE_WEEK = timedelta(days=7)
_ONE_MONTH = timedelta(days=_DAYS_IN_MONTH)

_WINDOW_DELTAS: tuple[tuple[str, timedelta], ...] = (
    ("24h", _ONE_DAY),
    ("7d", _ONE_WEEK),
    ("30d", _ONE_MONTH),
)

VALID_WINDOWS: frozenset[str] = frozenset(key for key, _ in _WINDOW_DELTAS)
_DEFAULT_WINDOW = "24h"

_RELIABILITY_QUERY = text(
    """
    SELECT
        counter->>'agent'      AS agent,
        counter->>'event_type' AS event_type,
        SUM((counter->>'count')::int) AS total
    FROM turn_events,
         jsonb_array_elements(payload->'counters') AS counter
    WHERE event_type = 'reliability_snapshot'
      AND created_at >= :since
    GROUP BY 1, 2
    ORDER BY 1, 2
    """
)


async def fetch_events(session: AsyncSession, session_id: str) -> list[dict[str, Any]]:
    """Get all events for a session."""
    return await helpers.joined_rows(session, tbl.game_events, session_id, order_col=tbl.game_events.c.scheduled_at)


async def fetch_scenes(session: AsyncSession, session_id: str) -> list[dict[str, Any]]:
    """Get all scenes (including historical) for a session."""
    return await helpers.joined_rows(session, tbl.scenes, session_id, order_col=tbl.scenes.c.scene_number)


async def fetch_knowledge_graph(session: AsyncSession, session_id: str) -> dict[str, Any]:
    """Get knowledge graph nodes and edges for a session."""
    gs_col = tbl.game_states.c
    gs_id_stmt = select(gs_col.id).where(gs_col.session_id == session_id)
    game_state_id = (await session.execute(gs_id_stmt)).scalar()
    if not game_state_id:
        return {"nodes": [], "edges": []}
    nodes = await rows_for_game_state(session, tbl.knowledge_nodes, game_state_id)
    edges = await rows_for_game_state(session, tbl.knowledge_edges, game_state_id)
    return {"nodes": nodes, "edges": edges}


async def fetch_session_models(session: AsyncSession, session_id: str) -> list[dict[str, Any]]:
    """Return distinct ``(agent_name, model, calls)`` rows actually dispatched for a session."""
    call_count = func.count().label("calls")
    stmt = (
        select(
            tbl.ai_call_logs.c.agent_name,
            tbl.ai_call_logs.c.model,
            call_count,
        )
        .where(tbl.ai_call_logs.c.session_id == session_id)
        .group_by(tbl.ai_call_logs.c.agent_name, tbl.ai_call_logs.c.model)
        .order_by(tbl.ai_call_logs.c.agent_name, call_count.desc())
    )
    rows_query = await session.execute(stmt)
    return [dict(row) for row in rows_query.mappings().all()]


def _delta_for_window(window: str) -> timedelta:
    """Return the timedelta for the given window key, defaulting to 24h."""
    for key, delta in _WINDOW_DELTAS:
        if key == window:
            return delta
    return _ONE_DAY


def _window_start(window: str) -> datetime:
    """Return the UTC start timestamp for the given window key."""
    return datetime.now(tz=UTC) - _delta_for_window(window)


def _to_row(mapping: Any) -> dict[str, object]:
    return {
        "agent": mapping["agent"],
        "event_type": mapping["event_type"],
        "total": int(mapping["total"]),
    }


async def reliability_aggregates(
    session: AsyncSession,
    window: str = _DEFAULT_WINDOW,
) -> list[dict[str, object]]:
    """Return ``{agent, event_type, total}`` reliability counters for a window (unknown → ``"24h"``)."""
    since = _window_start(window)
    query_result = await session.execute(_RELIABILITY_QUERY, {"since": since})
    return [_to_row(row) for row in query_result.mappings()]


class AdminQueries:
    """Read-only admin queries against the game database."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.get_knowledge_graph = partial(fetch_knowledge_graph, session)
        self.list_users = partial(repo_admin_users.list_users, session)
        self.get_user_detail = partial(repo_admin_users.get_user_detail, session)

    async def list_sessions(
        self,
        limit: int = 50,
        offset: int = 0,
        *,
        web_player_id: str | None = None,
        search: str | None = None,
    ) -> list[dict[str, Any]]:
        """List sessions with basic game info, optionally filtered by player identity."""
        stmt = (
            select(
                *repo_admin_users.SESSION_SUMMARY_COLUMNS,
                tbl.accounts.c.id.label("account_id"),
                tbl.accounts.c.email.label("account_email"),
                tbl.settings.c.name.label("setting"),
            )
            .outerjoin(tbl.game_states, tbl.game_states.c.session_id == tbl.sessions.c.id)
            .outerjoin(tbl.settings, tbl.settings.c.game_state_id == tbl.game_states.c.id)
            .outerjoin(tbl.accounts, tbl.accounts.c.id == tbl.sessions.c.web_player_id)
            .order_by(tbl.sessions.c.updated_at.desc(), tbl.sessions.c.id.desc())
            .limit(limit)
            .offset(offset)
        )
        if web_player_id is not None:
            stmt = stmt.where(tbl.sessions.c.web_player_id == web_player_id)
        if search:
            stmt = repo_admin_users.apply_search_filter(stmt, search)
        sessions_query = await self.session.execute(stmt)
        return list(map(dict, sessions_query.mappings()))

    async def get_session_detail(self, session_id: str) -> dict[str, Any] | None:
        """Get full session detail for admin view."""
        stmt = (
            select(
                tbl.sessions.c.id,
                tbl.sessions.c.web_player_id,
                tbl.sessions.c.state,
                tbl.sessions.c.language,
                tbl.sessions.c.title,
                tbl.sessions.c.archived_at,
                tbl.sessions.c.created_at,
                tbl.sessions.c.updated_at,
                tbl.accounts.c.id.label("account_id"),
                tbl.accounts.c.email.label("account_email"),
            )
            .outerjoin(tbl.accounts, tbl.accounts.c.id == tbl.sessions.c.web_player_id)
            .where(tbl.sessions.c.id == session_id)
        )
        session_row = (await self.session.execute(stmt)).mappings().first()
        if not session_row:
            return None
        detail: dict[str, Any] = {"session": dict(session_row)}

        gs_stmt = select(tbl.game_states).where(tbl.game_states.c.session_id == session_id)
        gs_mapping = (await self.session.execute(gs_stmt)).mappings().first()
        if not gs_mapping:
            detail["game_state"] = None
            return detail

        detail["game_state"] = dict(gs_mapping)
        await helpers.populate_detail(self.session, detail, gs_mapping[_COL_ID])
        return detail

    async def get_conversation_log(self, session_id: str) -> list[dict[str, Any]]:
        """Get conversation log for a session."""
        log_query = await self.session.execute(
            select(tbl.game_states.c.conversation_log).where(tbl.game_states.c.session_id == session_id),
        )
        row = log_query.scalar()
        return row if row else []

    async def get_npcs(self, session_id: str) -> list[dict[str, Any]]:
        """Get all NPCs for a session."""
        return await helpers.joined_rows(self.session, tbl.npcs, session_id)

    async def get_locations(self, session_id: str) -> list[dict[str, Any]]:
        """Get all locations for a session."""
        return await helpers.joined_rows(self.session, tbl.locations, session_id)

    async def get_npc_detail(self, session_id: str, npc_id: str) -> dict[str, Any] | None:
        """Return one NPC's row plus its memory graph subset, or ``None``."""
        return await helpers.fetch_npc_detail(self.session, session_id, npc_id)
