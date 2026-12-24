"""Read-only admin dashboard queries for GameRepository.

Reliability snapshots piggyback on the ``turn_events.payload`` JSONB column (ADR-0002).
"""

from __future__ import annotations

import asyncio
from datetime import UTC, datetime, timedelta
from typing import Any

from sqlalchemy import Table, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from db import repo_admin_users
from db import tables as tbl
from db._rows import fetch_first, fetch_rows, first_for_game_state, rows_for_game_state

_DEFAULT_WINDOW = "24h"
_WINDOWS = {
    _DEFAULT_WINDOW: timedelta(hours=24),
    "7d": timedelta(days=7),
    "30d": timedelta(days=30),
}
VALID_WINDOWS: frozenset[str] = frozenset(_WINDOWS)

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


async def _rows_for_session(
    session: AsyncSession, table: Table, session_id: str, *criteria: Any, order_by: Any = None
) -> list[dict[str, Any]]:
    """Fetch rows of a per-game-state *table* by session id, narrowed by *criteria*."""
    stmt = (
        select(table)
        .join(tbl.game_states, tbl.game_states.c.id == table.c.game_state_id)
        .where(tbl.game_states.c.session_id == session_id, *criteria)
    )
    return await fetch_rows(session, stmt if order_by is None else stmt.order_by(order_by))


async def fetch_events(session: AsyncSession, session_id: str) -> list[dict[str, Any]]:
    """Get all events for a session."""
    return await _rows_for_session(session, tbl.game_events, session_id, order_by=tbl.game_events.c.scheduled_at)


async def fetch_scenes(session: AsyncSession, session_id: str) -> list[dict[str, Any]]:
    """Get all scenes (including historical) for a session."""
    return await _rows_for_session(session, tbl.scenes, session_id, order_by=tbl.scenes.c.scene_number)


async def fetch_session_models(session: AsyncSession, session_id: str) -> list[dict[str, Any]]:
    """Return distinct ``(agent_name, model, calls)`` rows actually dispatched for a session."""
    logs = tbl.ai_call_logs.c
    calls = func.count().label("calls")
    stmt = (
        select(logs.agent_name, logs.model, calls)
        .where(logs.session_id == session_id)
        .group_by(logs.agent_name, logs.model)
        .order_by(logs.agent_name, calls.desc())
    )
    return await fetch_rows(session, stmt)


async def reliability_aggregates(session: AsyncSession, window: str = _DEFAULT_WINDOW) -> list[dict[str, Any]]:
    """Return ``{agent, event_type, total}`` reliability counters for a window (unknown → ``"24h"``)."""
    since = datetime.now(tz=UTC) - _WINDOWS.get(window, _WINDOWS[_DEFAULT_WINDOW])
    counters = await session.execute(_RELIABILITY_QUERY, {"since": since})
    return [dict(row) for row in counters.mappings()]


class AdminQueries:
    """Read-only admin queries against the game database."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def list_users(self, *, email_query: str | None = None) -> list[dict[str, Any]]:
        return await repo_admin_users.list_users(self.session, email_query=email_query)

    async def get_user_detail(self, account_id: str) -> dict[str, Any] | None:
        return await repo_admin_users.get_user_detail(self.session, account_id)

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
        return await fetch_rows(self.session, stmt)

    async def get_session_detail(self, session_id: str) -> dict[str, Any] | None:
        """Get full session detail for admin view."""
        stmt = (
            select(
                tbl.sessions,
                tbl.accounts.c.id.label("account_id"),
                tbl.accounts.c.email.label("account_email"),
            )
            .outerjoin(tbl.accounts, tbl.accounts.c.id == tbl.sessions.c.web_player_id)
            .where(tbl.sessions.c.id == session_id)
        )
        session_row = await fetch_first(self.session, stmt)
        if session_row is None:
            return None
        game_state = await fetch_first(
            self.session, select(tbl.game_states).where(tbl.game_states.c.session_id == session_id)
        )
        detail: dict[str, Any] = {"session": session_row, "game_state": game_state}
        if game_state is None:
            return detail
        game_state_id = game_state["id"]
        detail["setting"] = await first_for_game_state(self.session, tbl.settings, game_state_id)
        detail["player"] = await first_for_game_state(self.session, tbl.players, game_state_id)
        count_tables = {
            "location_count": tbl.locations,
            "npc_count": tbl.npcs,
            "knowledge_node_count": tbl.knowledge_nodes,
            "event_count": tbl.game_events,
        }
        counts = await asyncio.gather(
            *(
                self.session.execute(
                    select(func.count()).select_from(table).where(table.c.game_state_id == game_state_id)
                )
                for table in count_tables.values()
            )
        )
        detail.update({label: count.scalar() for label, count in zip(count_tables, counts, strict=True)})
        return detail

    async def get_conversation_log(self, session_id: str) -> list[dict[str, Any]]:
        """Get conversation log for a session."""
        stmt = select(tbl.game_states.c.conversation_log).where(tbl.game_states.c.session_id == session_id)
        return (await self.session.execute(stmt)).scalar() or []

    async def get_knowledge_graph(self, session_id: str) -> dict[str, list[dict[str, Any]]]:
        """Get knowledge graph nodes and edges for a session."""
        stmt = select(tbl.game_states.c.id).where(tbl.game_states.c.session_id == session_id)
        game_state_id = (await self.session.execute(stmt)).scalar()
        if game_state_id is None:
            return {"nodes": [], "edges": []}
        nodes = await rows_for_game_state(self.session, tbl.knowledge_nodes, game_state_id)
        edges = await rows_for_game_state(self.session, tbl.knowledge_edges, game_state_id)
        return {"nodes": nodes, "edges": edges}

    async def get_npcs(self, session_id: str) -> list[dict[str, Any]]:
        """Get all NPCs for a session."""
        return await _rows_for_session(self.session, tbl.npcs, session_id)

    async def get_locations(self, session_id: str) -> list[dict[str, Any]]:
        """Get all locations for a session."""
        return await _rows_for_session(self.session, tbl.locations, session_id)

    async def get_npc_detail(self, session_id: str, npc_id: str) -> dict[str, Any] | None:
        """Return one NPC's row plus the knowledge subgraph rooted at it, or ``None``.

        NPC UUIDs double as ``knowledge_edges.from_node_id``: NPCs are registered in the graph by UUID.
        """
        npcs = await _rows_for_session(self.session, tbl.npcs, session_id, tbl.npcs.c.id == npc_id)
        if not npcs:
            return None
        game_state_id = npcs[0]["game_state_id"]
        edges = await rows_for_game_state(
            self.session, tbl.knowledge_edges, game_state_id, tbl.knowledge_edges.c.from_node_id == npc_id
        )
        nodes: list[dict[str, Any]] = []
        if edges:
            targets = tbl.knowledge_nodes.c.id.in_({edge["to_node_id"] for edge in edges})
            nodes = await rows_for_game_state(self.session, tbl.knowledge_nodes, game_state_id, targets)
        return {"npc": npcs[0], "memory_nodes": nodes, "memory_edges": edges}
