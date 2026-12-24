"""State loading for GameRepository: rows back to domain objects."""

from __future__ import annotations

from typing import Any

from loguru import logger
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from db import tables as tbl
from db._rows import fetch_first, first_for_game_state, rows_for_game_state
from db.converters import world as conv_world
from db.converters.knowledge import row_to_knowledge_node
from db.converters.npc import row_to_npc
from db.repo_saver import GAME_STATE_FIELDS
from knowledge.graph import KnowledgeGraph
from knowledge.node import EdgeType
from models.game_state import GameState
from models.scene_action_log import SceneActionEntry
from timeline.event import GameEvent

LoadedState = tuple[GameState, KnowledgeGraph, list[GameEvent]]


def _hydrate_scene_action_log(raw_entries: list[dict[str, Any]] | None) -> list[SceneActionEntry]:
    """Rebuild scene-log entries from a JSONB column (NULL → ``[]``).

    One malformed entry must not brick the session load, so each is rebuilt independently and a
    rejected one is logged and dropped.
    """
    entries: list[SceneActionEntry] = []
    for raw in raw_entries or ():
        try:
            entries.append(SceneActionEntry(**raw))
        except ValidationError:
            logger.opt(exception=True).error(
                "Dropping malformed scene_action_log entry on load: {!r}",
                raw,
            )
    return entries


async def load_knowledge_graph(session: AsyncSession, game_state_id: str) -> KnowledgeGraph:
    """Load knowledge graph nodes and edges from the database."""
    kg = KnowledgeGraph()
    for node_row in await rows_for_game_state(session, tbl.knowledge_nodes, game_state_id):
        kg.add_node(row_to_knowledge_node(node_row))
    for edge_row in await rows_for_game_state(session, tbl.knowledge_edges, game_state_id):
        kg.add_edge(
            edge_row["from_node_id"],
            edge_row["to_node_id"],
            EdgeType(edge_row["edge_type"]),
            edge_row["metadata_"],
        )
    return kg


async def load_state(session: AsyncSession, session_id: str) -> LoadedState | None:
    """Load full game state from PG. Returns None if no game exists."""
    gs_row = await fetch_first(session, select(tbl.game_states).where(tbl.game_states.c.session_id == session_id))
    if gs_row is None:
        return None
    game_state_id = gs_row["id"]
    setting_row = await first_for_game_state(session, tbl.settings, game_state_id)
    if setting_row is None:
        return None

    kg = await load_knowledge_graph(session, game_state_id)
    game_state = GameState(setting=conv_world.row_to_setting(setting_row), knowledge_graph=kg)
    game_state.uuid = game_state_id
    for name in GAME_STATE_FIELDS:
        setattr(game_state, name, gs_row[name])
    game_state.scene_action_log = _hydrate_scene_action_log(gs_row["scene_action_log"])
    game_state.world_state = conv_world.dict_to_world_state(gs_row["world_state"])

    player_row = await first_for_game_state(session, tbl.players, game_state_id)
    if player_row:
        game_state.player = conv_world.row_to_player(player_row)
    scene_row = await first_for_game_state(session, tbl.scenes, game_state_id, tbl.scenes.c.is_current.is_(True))
    if scene_row:
        game_state.current_scene = conv_world.row_to_scene(scene_row)
    for location_row in await rows_for_game_state(session, tbl.locations, game_state_id):
        location = conv_world.row_to_location(location_row)
        game_state.locations[location.uuid] = location
    for npc_row in await rows_for_game_state(session, tbl.npcs, game_state_id):
        npc = row_to_npc(npc_row)
        game_state.npcs[npc.uuid] = npc
    event_rows = await rows_for_game_state(session, tbl.game_events, game_state_id)
    return game_state, kg, [conv_world.row_to_game_event(event_row) for event_row in event_rows]
