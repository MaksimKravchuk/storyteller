"""Shared knowledge-graph memory builders for memory, rumor and preservation tests.

``build_rome_state`` lays out one city (Rome) with three child rooms
(Tavern, Market, Forum) and places each resident in its ``location_id``;
``attach_memory`` / ``add_session_memory`` link a ``PERSONAL_EXPERIENCE``
node to an NPC via ``WITNESSED``.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID

from knowledge.graph import KnowledgeGraph
from knowledge.memory import MemoryManager
from knowledge.node import CanonSource, EdgeType, KnowledgeNode, KnowledgeScope, KnowledgeSource
from llm.message import LLMResponse
from models import game_state as _game_state
from models import location as _location
from models import npc_card as _npc_card
from tests._factories import make_game_state
from tests._uuid_helpers import make_uuid

CITY_ID = make_uuid("loc-city-rome")
TAVERN_ID = make_uuid("loc-tavern")
MARKET_ID = make_uuid("loc-market")
FORUM_ID = make_uuid("loc-forum")
ROOMS = (
    (TAVERN_ID, "Tavern", "building"),
    (MARKET_ID, "Market", "building"),
    (FORUM_ID, "Forum", "plaza"),
)
GameState = _game_state.GameState
Location = _location.Location
NPCCard = _npc_card.NPCCard
MEMORY_TEXT = "The player confessed to stealing the senator's ring."


def build_rome_state(
    *residents: NPCCard,
    rooms: tuple[tuple[UUID, str, str], ...] = ROOMS,
    register_actors: bool = True,
) -> GameState:
    """Build Rome (city) with ``rooms`` as children; each resident lives at its ``location_id``."""
    game_state = make_game_state()
    game_state.locations[CITY_ID] = Location(name="Rome", location_type="city", parent_location_id=None)
    for room_id, room_name, room_type in rooms:
        game_state.locations[room_id] = Location(
            name=room_name,
            location_type=room_type,
            parent_location_id=CITY_ID,
            npcs_present=[npc.uuid for npc in residents if npc.location_id == room_id],
        )
    for npc in residents:
        game_state.npcs[npc.uuid] = npc
        if register_actors:
            game_state.knowledge_graph.register_actor_node(npc.uuid, label=npc.name)
    return game_state


def attach_memory(graph: KnowledgeGraph, npc_id: UUID, text: str, **node_fields: Any) -> KnowledgeNode:
    """Add a LOCAL ``PERSONAL_EXPERIENCE`` node (fields overridable) witnessed by ``npc_id``."""
    memory = KnowledgeNode(
        text=text,
        **{"scope": KnowledgeScope.LOCAL, "source": KnowledgeSource.PERSONAL_EXPERIENCE, **node_fields},
    )
    graph.add_node(memory)
    graph.add_edge(npc_id, memory.uuid, EdgeType.WITNESSED)
    return memory


def add_session_memory(
    graph: KnowledgeGraph, npc_id: UUID, text: str = MEMORY_TEXT, **node_fields: Any
) -> KnowledgeNode:
    """Attach a SESSION-canon tavern memory (timestamp 1.0 unless overridden) to ``npc_id``."""
    session_fields = {"canon": CanonSource.SESSION, "location_id": TAVERN_ID, "timestamp": 1.0, **node_fields}
    return attach_memory(graph, npc_id, text, **session_fields)


def hearsay_nodes_at(graph: KnowledgeGraph, location_id: UUID) -> list[KnowledgeNode]:
    """Return every HEARSAY node anchored at ``location_id``."""
    hearsay = (node for node in graph.all_nodes() if node.source == KnowledgeSource.HEARSAY)
    return [node for node in hearsay if node.location_id == location_id]


def make_memory_manager(summary: str | None = None) -> tuple[MemoryManager, KnowledgeGraph, AsyncMock]:
    """Return a MemoryManager over a fresh graph; a ``summary`` stubs every LLM reply with that body."""
    graph = KnowledgeGraph()
    llm = AsyncMock()
    if summary is not None:
        llm.send_message = AsyncMock(return_value=LLMResponse(body=summary, model="stub", usage={}))
    return MemoryManager(graph=graph, llm_client=llm), graph, llm
