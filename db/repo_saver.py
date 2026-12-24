"""State saving for GameRepository: upsert game_states, replace child rows."""

from __future__ import annotations

from typing import Any

from sqlalchemy import Table, delete, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from db import tables as tbl
from db.converters import world as conv_world
from db.converters._common import models_to_rows
from db.converters.knowledge import knowledge_edge_to_row, knowledge_node_to_row
from db.converters.npc import npc_to_row
from knowledge.graph import KnowledgeGraph
from models.game_state import GameState
from timeline.event import GameEvent

# ``game_states`` columns stored as-is from the same-named GameState attribute.
GAME_STATE_FIELDS = (
    "turn_count",
    "round_number",
    "scene_number",
    "game_clock",
    "game_time",
    "conversation_log",
    "scene_conversation_log",
    "pending_clarification",
)


async def _replace_rows(session: AsyncSession, table: Table, game_state_id: str, rows: list[dict[str, Any]]) -> None:
    """Delete all rows for game_state_id, then bulk-insert replacements."""
    await session.execute(delete(table).where(table.c.game_state_id == game_state_id))
    if rows:
        await session.execute(table.insert(), rows)


async def _upsert_row(session: AsyncSession, table: Table, row: dict[str, Any], key: str = "game_state_id") -> None:
    """Upsert a single row keyed by *key* (``game_state_id`` for one-to-one tables)."""
    changes = {name: column for name, column in row.items() if name not in {"id", "game_state_id"}}
    stmt = pg_insert(table).values(**row).on_conflict_do_update(index_elements=[key], set_=changes)
    await session.execute(stmt)


async def save_state(
    session: AsyncSession,
    session_id: str,
    game_state: GameState,
    knowledge_graph: KnowledgeGraph,
    events: list[GameEvent],
) -> None:
    """Persist full game state to PG (upsert game_states and one-to-one rows, replace collections)."""
    state_columns = {name: getattr(game_state, name) for name in GAME_STATE_FIELDS}
    state_columns["scene_action_log"] = models_to_rows(game_state.scene_action_log)
    state_columns["world_state"] = conv_world.world_state_to_dict(game_state.world_state)
    stmt = (
        pg_insert(tbl.game_states)
        .values(id=game_state.uuid, session_id=session_id, **state_columns)
        .on_conflict_do_update(index_elements=["session_id"], set_=state_columns)
        .returning(tbl.game_states.c.id)
    )
    game_state_id = (await session.execute(stmt)).scalar_one()
    # ON CONFLICT (session_id) keeps the existing row's id, so a fresh
    # game started for a session that already had one reuses the old id
    # in the DB. Mirror that onto the in-memory state so snapshots and
    # subsequent ownership checks agree with what load_game_state reads.
    game_state.uuid = game_state_id
    await session.flush()

    await _upsert_row(session, tbl.settings, conv_world.setting_to_row(game_state.setting, game_state_id))
    await _upsert_row(session, tbl.players, conv_world.player_to_row(game_state.player, game_state_id))

    # Past scenes stay as history; only the current one is upserted.
    scenes = tbl.scenes
    await session.execute(
        update(scenes)
        .where(scenes.c.game_state_id == game_state_id, scenes.c.is_current.is_(True))
        .values(is_current=False)
    )
    if game_state.current_scene:
        scene_row = conv_world.scene_to_row(
            game_state.current_scene, game_state_id, is_current=True, scene_number=game_state.scene_number
        )
        await _upsert_row(session, scenes, scene_row, key="id")

    locations = [conv_world.location_to_row(loc, game_state_id) for loc in game_state.locations.values()]
    await _replace_rows(session, tbl.locations, game_state_id, locations)
    npcs = [npc_to_row(npc, game_state_id) for npc in game_state.npcs.values()]
    await _replace_rows(session, tbl.npcs, game_state_id, npcs)
    nodes = [knowledge_node_to_row(node, game_state_id) for node in knowledge_graph.all_nodes()]
    await _replace_rows(session, tbl.knowledge_nodes, game_state_id, nodes)
    edges = [knowledge_edge_to_row(game_state_id, *edge) for edge in knowledge_graph.all_edges()]
    await _replace_rows(session, tbl.knowledge_edges, game_state_id, edges)
    event_rows = [conv_world.game_event_to_row(event, game_state_id) for event in events]
    await _replace_rows(session, tbl.game_events, game_state_id, event_rows)
