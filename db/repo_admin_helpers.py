"""Helper functions for admin queries, including the NPC-detail memory subgraph."""

from __future__ import annotations

import asyncio
from typing import Any

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from db import tables as tbl


async def load_first_row(session: AsyncSession, table: Any, game_state_id: str) -> dict | None:
    """Load the first row from a table filtered by game_state_id."""
    stmt = select(table).where(table.c.game_state_id == game_state_id)
    query = await session.execute(stmt)
    row = query.mappings().first()
    return dict(row) if row else None


def count_stmt(table, game_state_id: str):  # type: ignore[no-untyped-def]
    """Build a COUNT query filtered by game_state_id."""
    base = select(func.count()).select_from(table)
    return base.where(table.c.game_state_id == game_state_id)


async def load_entity_counts(session: AsyncSession, detail: dict[str, Any], game_state_id: str) -> None:
    """Load entity counts into the detail dict."""
    count_tables = (
        ("location_count", tbl.locations),
        ("npc_count", tbl.npcs),
        ("knowledge_node_count", tbl.knowledge_nodes),
        ("event_count", tbl.game_events),
    )
    count_results = await asyncio.gather(
        *[session.execute(count_stmt(table, game_state_id)) for _, table in count_tables],
    )
    for (label, _), count_query in zip(count_tables, count_results):
        detail[label] = count_query.scalar()


async def populate_detail(session: AsyncSession, detail: dict[str, Any], game_state_id: str) -> None:
    """Load setting, player, and entity counts into the detail dict."""
    detail["setting"] = await load_first_row(session, tbl.settings, game_state_id)
    detail["player"] = await load_first_row(session, tbl.players, game_state_id)
    await load_entity_counts(session, detail, game_state_id)


async def joined_rows(session: AsyncSession, table: Any, session_id: str, order_col: Any = None) -> list[dict]:
    """Fetch rows from *table* joined to game_states via session_id."""
    stmt = (
        select(table)
        .join(tbl.game_states, tbl.game_states.c.id == table.c.game_state_id)
        .where(tbl.game_states.c.session_id == session_id)
    )
    if order_col is not None:
        stmt = stmt.order_by(order_col)
    rows = await session.execute(stmt)
    return list(map(dict, rows.mappings()))


async def joined_rows_by_gs(session: AsyncSession, table: Any, game_state_id: str) -> list[dict]:
    """Fetch every row in *table* where ``game_state_id`` matches, as plain dicts."""
    stmt = select(table).where(table.c.game_state_id == game_state_id)
    rows = await session.execute(stmt)
    return list(map(dict, rows.mappings()))


async def _fetch_npc_row(session: AsyncSession, session_id: str, npc_id: str) -> dict | None:
    """Return the NPC row joined to its owning session, or ``None`` when absent."""
    stmt = (
        select(tbl.npcs)
        .join(tbl.game_states, tbl.game_states.c.id == tbl.npcs.c.game_state_id)
        .where(tbl.game_states.c.session_id == session_id)
        .where(tbl.npcs.c.id == npc_id)
    )
    raw = (await session.execute(stmt)).mappings().first()
    return dict(raw) if raw else None


async def _fetch_edges_from(session: AsyncSession, game_state_id: str, npc_id: str) -> list[dict]:
    """Return edges rooted at ``npc_id`` within ``game_state_id``."""
    ke_cols = tbl.knowledge_edges.c
    stmt = select(tbl.knowledge_edges).where(ke_cols.game_state_id == game_state_id)
    stmt = stmt.where(ke_cols.from_node_id == npc_id)
    rows = await session.execute(stmt)
    return list(map(dict, rows.mappings()))


async def _fetch_nodes_by_ids(
    session: AsyncSession,
    game_state_id: str,
    node_ids: set[str],
) -> list[dict]:
    """Return knowledge nodes in ``game_state_id`` whose ids appear in ``node_ids``."""
    kn_cols = tbl.knowledge_nodes.c
    stmt = select(tbl.knowledge_nodes).where(kn_cols.game_state_id == game_state_id)
    stmt = stmt.where(kn_cols.id.in_(node_ids))
    rows = await session.execute(stmt)
    return list(map(dict, rows.mappings()))


async def _fetch_memory_subgraph(
    session: AsyncSession,
    game_state_id: str,
    npc_id: str,
) -> tuple[list[dict], list[dict]]:
    """Return ``(nodes, edges)`` of the knowledge subgraph rooted at ``npc_id``.

    ``npcs`` UUIDs double as the ``from_node_id`` in ``knowledge_edges`` because
    :func:`knowledge.graph.register_actor_node` registers NPCs by their UUID.
    """
    edges = await _fetch_edges_from(session, game_state_id, npc_id)
    if not edges:
        return ([], [])
    target_ids = {edge["to_node_id"] for edge in edges}
    nodes = await _fetch_nodes_by_ids(session, game_state_id, target_ids)
    return (nodes, edges)


async def fetch_npc_detail(session: AsyncSession, session_id: str, npc_id: str) -> dict | None:
    """Return an NPC detail payload (row + memory nodes + edges) or ``None``."""
    npc_row = await _fetch_npc_row(session, session_id, npc_id)
    if npc_row is None:
        return None
    nodes, edges = await _fetch_memory_subgraph(session, npc_row["game_state_id"], npc_id)
    return {"npc": npc_row, "memory_nodes": nodes, "memory_edges": edges}
