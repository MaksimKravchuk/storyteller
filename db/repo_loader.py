"""State loading for GameRepository: rows back to domain objects."""

from __future__ import annotations

from typing import Any

from loguru import logger
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from db import tables as tbl
from db.converters import knowledge as conv_knowledge, npc as conv_npc, world as conv_world
from db.repo_saver import GAME_STATE_FIELDS
from knowledge import graph as graph_mod, node as node_mod
from models import game_state as gs_mod, scene_action_log as sal_mod
from timeline.event import GameEvent

_COL_ID = "id"
_IS_CURRENT_SCENE = tbl.scenes.c.is_current.is_(True)

LoadedState = tuple[gs_mod.GameState, graph_mod.KnowledgeGraph, list[GameEvent]]


async def rows_for_game_state(session: AsyncSession, table: Any, game_state_id: str, *criteria: Any) -> list[dict]:
    """Return every *table* row of *game_state_id* (narrowed by *criteria*) as plain dicts."""
    stmt = select(table).where(table.c.game_state_id == game_state_id, *criteria)
    rows = await session.execute(stmt)
    return list(map(dict, rows.mappings()))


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
    """Build a GameState from a DB row, setting, and knowledge graph (absent columns keep model defaults)."""
    game_state = gs_mod.GameState(setting=setting, knowledge_graph=kg)
    game_state.uuid = gs_row[_COL_ID]
    for name in gs_row.keys() & GAME_STATE_FIELDS:
        setattr(game_state, name, gs_row[name])
    game_state.scene_action_log = _hydrate_scene_action_log(gs_row.get("scene_action_log"))
    game_state.world_state = conv_world.dict_to_world_state(gs_row.get("world_state"))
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
    setting_row = await load_first_row(session, tbl.settings, gs_row[_COL_ID])
    if setting_row is None:
        return None
    return gs_row, conv_world.row_to_setting(setting_row)


async def load_knowledge_graph(session: AsyncSession, game_state_id: str) -> graph_mod.KnowledgeGraph:
    """Load knowledge graph nodes and edges from the database."""
    kg = graph_mod.KnowledgeGraph()
    for node_row in await rows_for_game_state(session, tbl.knowledge_nodes, game_state_id):
        kg.add_node(conv_knowledge.row_to_knowledge_node(node_row))
    for edge_row in await rows_for_game_state(session, tbl.knowledge_edges, game_state_id):
        kg.add_edge(
            edge_row["from_node_id"],
            edge_row["to_node_id"],
            node_mod.EdgeType(edge_row["edge_type"]),
            edge_row["metadata_"] if edge_row["metadata_"] else None,
        )
    return kg


async def load_first_row(session: AsyncSession, table: Any, game_state_id: str, *criteria: Any) -> dict | None:
    """Return the first matching row of :func:`rows_for_game_state`, or ``None``."""
    rows = await rows_for_game_state(session, table, game_state_id, *criteria)
    return rows[0] if rows else None


async def _load_entities(session: AsyncSession, game_state_id: str, game_state: gs_mod.GameState) -> list[GameEvent]:
    """Load player, current scene, locations, and NPCs into game_state; return the events."""
    player_row = await load_first_row(session, tbl.players, game_state_id)
    if player_row:
        game_state.player = conv_world.row_to_player(player_row)
    scene_row = await load_first_row(session, tbl.scenes, game_state_id, _IS_CURRENT_SCENE)
    if scene_row:
        game_state.current_scene = conv_world.row_to_scene(scene_row)
    locations = map(conv_world.row_to_location, await rows_for_game_state(session, tbl.locations, game_state_id))
    game_state.locations.update((loc.uuid, loc) for loc in locations)
    npcs = map(conv_npc.row_to_npc, await rows_for_game_state(session, tbl.npcs, game_state_id))
    game_state.npcs.update((npc.uuid, npc) for npc in npcs)
    event_rows = await rows_for_game_state(session, tbl.game_events, game_state_id)
    return [conv_world.row_to_game_event(event_row) for event_row in event_rows]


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
        return game_state, kg, await _load_entities(self._session, gs_row[_COL_ID], game_state)
