"""State loading for GameRepository: rows back to domain objects."""

from __future__ import annotations

from typing import Any

from loguru import logger
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from db import tables as tbl
from db.converters import (
    event as conv_event,
    knowledge as conv_knowledge,
    location as conv_loc,
    npc as conv_npc,
    player as conv_player,
    scene as conv_scene,
    setting as conv_setting,
    world_state as conv_world_state,
)
from knowledge import graph as graph_mod, node as node_mod
from models import game_state as gs_mod, scene_action_log as sal_mod
from timeline.event import GameEvent

_COL_ID = "id"

LoadedState = tuple[gs_mod.GameState, graph_mod.KnowledgeGraph, list[GameEvent]]


def _hydrate_scene_action_log(raw_entries: list[dict] | None) -> list[sal_mod.SceneActionEntry]:
    """Rebuild :class:`SceneActionEntry` objects from a JSONB column.

    The DB column has ``server_default='[]'`` so the value should be a
    list, but a NULL coming back from a pre-migration row is normalised
    to an empty list here.

    The scene log is enrichment data: a single malformed or stale row
    (e.g. a pre-validator PLAYER entry with no ``actor_uuid``) must not
    brick the whole session load, so each entry is rebuilt
    independently and a rejected one is dropped *loudly* rather than
    propagating ``ValidationError``.
    """
    if not raw_entries:
        return []
    entries: list[sal_mod.SceneActionEntry] = []
    for raw in raw_entries:
        try:
            entries.append(sal_mod.SceneActionEntry(**raw))
        except ValidationError:
            logger.opt(exception=True).error(
                "Dropping malformed scene_action_log entry on load: {!r}",
                raw,
            )
    return entries


def hydrate_game_state(gs_row: dict, setting: Any, kg: graph_mod.KnowledgeGraph) -> gs_mod.GameState:
    """Build a GameState from a DB row, setting, and knowledge graph."""
    game_state = gs_mod.GameState(setting=setting, knowledge_graph=kg)
    game_state.uuid = gs_row[_COL_ID]
    game_state.turn_count = gs_row["turn_count"]
    game_state.round_number = gs_row.get("round_number", 0)
    game_state.scene_number = gs_row.get("scene_number", 0)
    game_state.game_clock = gs_row["game_clock"]
    game_state.game_time = gs_row["game_time"]
    game_state.conversation_log = gs_row["conversation_log"]
    game_state.scene_conversation_log = gs_row.get("scene_conversation_log", [])
    game_state.scene_action_log = _hydrate_scene_action_log(gs_row.get("scene_action_log"))
    game_state.pending_clarification = gs_row.get("pending_clarification")
    game_state.world_state = conv_world_state.dict_to_world_state(gs_row.get("world_state"))
    return game_state


async def load_gs_and_setting(session: AsyncSession, session_id: str) -> tuple[dict, Any] | None:
    """Load game_states row and setting, or return None."""
    gs_query = await session.execute(
        select(tbl.game_states).where(tbl.game_states.c.session_id == session_id),
    )
    gs_mapping = gs_query.mappings().first()
    if gs_mapping is None:
        return None
    gs_row = dict(gs_mapping)

    setting_query = await session.execute(
        select(tbl.settings).where(tbl.settings.c.game_state_id == gs_row[_COL_ID]),
    )
    setting_row = setting_query.mappings().first()
    if setting_row is None:
        return None
    return gs_row, conv_setting.row_to_setting(dict(setting_row))


async def load_knowledge_graph(session: AsyncSession, game_state_id: str) -> graph_mod.KnowledgeGraph:
    """Load knowledge graph nodes and edges from the database."""
    kg = graph_mod.KnowledgeGraph()
    nodes_query = await session.execute(
        select(tbl.knowledge_nodes).where(tbl.knowledge_nodes.c.game_state_id == game_state_id),
    )
    for row in nodes_query.mappings():
        node = conv_knowledge.row_to_knowledge_node(dict(row))
        kg.add_node(node)

    edges_query = await session.execute(
        select(tbl.knowledge_edges).where(tbl.knowledge_edges.c.game_state_id == game_state_id),
    )
    for row in edges_query.mappings():
        kg.add_edge(
            row["from_node_id"],
            row["to_node_id"],
            node_mod.EdgeType(row["edge_type"]),
            row["metadata_"] if row["metadata_"] else None,
        )
    return kg


async def _load_player(session: AsyncSession, game_state_id: str, game_state: gs_mod.GameState) -> None:
    stmt = select(tbl.players).where(tbl.players.c.game_state_id == game_state_id)
    row = (await session.execute(stmt)).mappings().first()
    if row:
        game_state.player = conv_player.row_to_player(dict(row))


async def _load_locations(session: AsyncSession, game_state_id: str, game_state: gs_mod.GameState) -> None:
    stmt = select(tbl.locations).where(tbl.locations.c.game_state_id == game_state_id)
    for row in (await session.execute(stmt)).mappings():
        loc = conv_loc.row_to_location(dict(row))
        game_state.locations[loc.uuid] = loc


async def _load_npcs(session: AsyncSession, game_state_id: str, game_state: gs_mod.GameState) -> None:
    stmt = select(tbl.npcs).where(tbl.npcs.c.game_state_id == game_state_id)
    for row in (await session.execute(stmt)).mappings():
        npc = conv_npc.row_to_npc(dict(row))
        game_state.npcs[npc.uuid] = npc


async def _load_scene_and_events(
    session: AsyncSession,
    game_state_id: str,
    game_state: gs_mod.GameState,
) -> list[GameEvent]:
    """Load current scene into game_state and return events list."""
    scene_query = await session.execute(
        select(tbl.scenes).where(
            tbl.scenes.c.game_state_id == game_state_id,
            tbl.scenes.c.is_current.is_(True),
        ),
    )
    scene_row = scene_query.mappings().first()
    if scene_row:
        game_state.current_scene = conv_scene.row_to_scene(dict(scene_row))

    events_query = await session.execute(
        select(tbl.game_events).where(tbl.game_events.c.game_state_id == game_state_id),
    )
    return [conv_event.row_to_game_event(dict(event_row)) for event_row in events_query.mappings()]


async def _load_entities_and_scene(
    session: AsyncSession,
    game_state_id: str,
    game_state: gs_mod.GameState,
) -> list[GameEvent]:
    """Load player, locations, NPCs, scene, and events into game_state."""
    await _load_player(session, game_state_id, game_state)
    await _load_locations(session, game_state_id, game_state)
    await _load_npcs(session, game_state_id, game_state)
    return await _load_scene_and_events(session, game_state_id, game_state)


class StateLoader:
    """Loads full game state from the database."""

    def __init__(self, session: AsyncSession) -> None:
        self._session = session

    async def load(self, session_id: str) -> LoadedState | None:
        """Load full game state from PG. Returns None if no game exists."""
        base = await load_gs_and_setting(self._session, session_id)
        if base is None:
            return None
        gs_row, setting = base

        kg = await load_knowledge_graph(self._session, gs_row[_COL_ID])
        game_state = hydrate_game_state(gs_row, setting, kg)
        return game_state, kg, await _load_entities_and_scene(self._session, gs_row[_COL_ID], game_state)
