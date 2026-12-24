"""State saving for GameRepository: upsert game_states, replace child rows."""

from __future__ import annotations

from typing import Any

from sqlalchemy import delete, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncSession

from db import tables as tbl
from db.converters import knowledge as conv_knowledge
from db.converters import npc as conv_npc
from db.converters import world as conv_world
from db.converters._common import models_to_rows
from knowledge.graph import KnowledgeGraph
from models.game_state import GameState
from timeline.event import GameEvent

_COL_ID = "id"
_COL_GAME_STATE_ID = "game_state_id"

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


def updatable_fields(row: dict[str, Any]) -> dict[str, Any]:
    """Return row fields excluding primary/foreign key columns."""
    skip = {_COL_ID, _COL_GAME_STATE_ID}
    return {key: col_val for key, col_val in row.items() if key not in skip}


async def replace_rows(session: AsyncSession, table: Any, game_state_id: str, rows: list[Any]) -> None:
    """Delete all rows for game_state_id, then bulk-insert replacements."""
    del_stmt = delete(table).where(table.c.game_state_id == game_state_id)
    await session.execute(del_stmt)
    if rows:
        await session.execute(table.insert(), rows)


async def upsert_row(session: AsyncSession, table: Any, row: dict[str, Any], key: str = _COL_GAME_STATE_ID) -> None:
    """Upsert a single row keyed by *key* (``game_state_id`` for one-to-one tables)."""
    stmt = pg_insert(table).values(**row)
    stmt = stmt.on_conflict_do_update(index_elements=[key], set_=updatable_fields(row))
    await session.execute(stmt)


async def _save_scene(session: AsyncSession, game_state_id: str, game_state: GameState) -> None:
    """Preserve historical scenes and upsert the current one."""
    await session.execute(
        update(tbl.scenes)
        .where(tbl.scenes.c.game_state_id == game_state_id)
        .where(tbl.scenes.c.is_current.is_(True))
        .values(is_current=False),
    )
    if game_state.current_scene:
        row = conv_world.scene_to_row(
            game_state.current_scene,
            game_state_id,
            is_current=True,
            scene_number=game_state.scene_number,
        )
        await upsert_row(session, tbl.scenes, row, key=_COL_ID)


async def _persist_children(
    session: AsyncSession,
    game_state_id: str,
    game_state: GameState,
    knowledge_graph: KnowledgeGraph,
    events: list[GameEvent],
) -> None:
    """Upsert the one-to-one rows and current scene, then delete+insert every child collection."""
    await upsert_row(session, tbl.settings, conv_world.setting_to_row(game_state.setting, game_state_id))
    await upsert_row(session, tbl.players, conv_world.player_to_row(game_state.player, game_state_id))
    await _save_scene(session, game_state_id, game_state)
    await _replace_collections(session, game_state_id, game_state, knowledge_graph, events)


async def _replace_collections(
    session: AsyncSession,
    game_state_id: str,
    game_state: GameState,
    knowledge_graph: KnowledgeGraph,
    events: list[GameEvent],
) -> None:
    locations = [conv_world.location_to_row(loc, game_state_id) for loc in game_state.locations.values()]
    await replace_rows(session, tbl.locations, game_state_id, locations)
    npcs = [conv_npc.npc_to_row(npc, game_state_id) for npc in game_state.npcs.values()]
    await replace_rows(session, tbl.npcs, game_state_id, npcs)
    nodes = [conv_knowledge.knowledge_node_to_row(node, game_state_id) for node in knowledge_graph.all_nodes()]
    await replace_rows(session, tbl.knowledge_nodes, game_state_id, nodes)
    edges = [conv_knowledge.knowledge_edge_to_row(game_state_id, *edge) for edge in knowledge_graph.all_edges()]
    await replace_rows(session, tbl.knowledge_edges, game_state_id, edges)
    event_rows = [conv_world.game_event_to_row(ev, game_state_id) for ev in events or ()]
    await replace_rows(session, tbl.game_events, game_state_id, event_rows)


class StateSaver:
    """Persists full game state to the database."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def save(
        self,
        session_id: str,
        game_state: GameState,
        knowledge_graph: KnowledgeGraph,
        events: list[GameEvent],
    ) -> None:
        """Persist full game state to PG (upsert game_states, delete+insert children)."""
        state_columns = {name: getattr(game_state, name) for name in GAME_STATE_FIELDS}
        state_columns["scene_action_log"] = models_to_rows(game_state.scene_action_log)
        state_columns["world_state"] = conv_world.world_state_to_dict(game_state.world_state)
        stmt = (
            pg_insert(tbl.game_states)
            .values(id=game_state.uuid, session_id=session_id, **state_columns)
            .on_conflict_do_update(index_elements=["session_id"], set_=state_columns)
            .returning(tbl.game_states.c.id)
        )
        game_state_id = (await self._session.execute(stmt)).scalar_one()
        # ON CONFLICT (session_id) keeps the existing row's id, so a fresh
        # game started for a session that already had one reuses the old id
        # in the DB. Mirror that onto the in-memory state so snapshots and
        # subsequent ownership checks agree with what load_game_state reads.
        game_state.uuid = game_state_id
        await self._session.flush()
        await _persist_children(self._session, game_state_id, game_state, knowledge_graph, events)
