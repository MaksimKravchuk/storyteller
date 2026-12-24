"""Helper functions for admin queries, including the NPC-detail memory subgraph."""

from __future__ import annotations

import asyncio
from typing import Any

from sqlalchemy import Select, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from db import tables as tbl
from db.repo_loader import load_first_row, rows_for_game_state


def count_stmt(table: Any, game_state_id: str) -> Select[Any]:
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
    for (label, _), count_query in zip(count_tables, count_results, strict=True):
        detail[label] = count_query.scalar()


async def populate_detail(session: AsyncSession, detail: dict[str, Any], game_state_id: str) -> None:
    """Load setting, player, and entity counts into the detail dict."""
    detail["setting"] = await load_first_row(session, tbl.settings, game_state_id)
    detail["player"] = await load_first_row(session, tbl.players, game_state_id)
    await load_entity_counts(session, detail, game_state_id)


async def joined_rows(
    session: AsyncSession,
    table: Any,
    session_id: str,
    *criteria: Any,
    order_col: Any = None,
) -> list[dict[str, Any]]:
    """Fetch rows from *table* joined to game_states via session_id, narrowed by *criteria*."""
    stmt = (
        select(table)
        .join(tbl.game_states, tbl.game_states.c.id == table.c.game_state_id)
        .where(tbl.game_states.c.session_id == session_id, *criteria)
    )
    if order_col is not None:
        stmt = stmt.order_by(order_col)
    rows = await session.execute(stmt)
    return list(map(dict, rows.mappings()))


async def fetch_npc_detail(session: AsyncSession, session_id: str, npc_id: str) -> dict[str, Any] | None:
    """Return an NPC detail payload (row + memory nodes + edges) or ``None``."""
    is_npc = tbl.npcs.c.id == npc_id
    npc_rows = await joined_rows(session, tbl.npcs, session_id, is_npc)
    if not npc_rows:
        return None
    nodes, edges = await _memory_subgraph(session, npc_rows[0]["game_state_id"], npc_id)
    return {"npc": npc_rows[0], "memory_nodes": nodes, "memory_edges": edges}


async def _memory_subgraph(session: AsyncSession, game_state_id: str, npc_id: str) -> tuple[list[Any], list[Any]]:
    """Return ``(nodes, edges)`` of the knowledge subgraph rooted at ``npc_id``.

    ``npcs`` UUIDs double as the ``from_node_id`` in ``knowledge_edges`` because
    :func:`knowledge.graph.register_actor_node` registers NPCs by their UUID.
    """
    from_npc = tbl.knowledge_edges.c.from_node_id == npc_id
    edges = await rows_for_game_state(session, tbl.knowledge_edges, game_state_id, from_npc)
    if not edges:
        return [], []
    target_ids = {edge["to_node_id"] for edge in edges}
    is_target = tbl.knowledge_nodes.c.id.in_(target_ids)
    return await rows_for_game_state(session, tbl.knowledge_nodes, game_state_id, is_target), edges
