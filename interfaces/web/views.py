"""Project player-facing ``GameState`` fields into the web API's ``CharacterInfo`` and ``WorldView`` payloads."""

from __future__ import annotations

from interfaces.web.view_schemas import (
    CharacterInfo,
    FactSource,
    KnownNPC,
    LocationNode,
    MapView,
    RememberedFact,
    ScenePerson,
    WorldClock,
    WorldView,
)
from knowledge.node import KnowledgeSource
from models.game_state import GameState
from models.inventory import Inventory, PhysicalItem
from models.location import Location
from models.scene import SceneNPC

# Explicit enum -> wire mapping: a new ``KnowledgeSource`` member fails with a ``KeyError`` here
# instead of a pydantic validation error far from the cause.
_SOURCE_WIRE: dict[KnowledgeSource, FactSource] = {
    KnowledgeSource.FACT: "FACT",
    KnowledgeSource.RUMOR: "RUMOR",
    KnowledgeSource.PERSONAL_EXPERIENCE: "PERSONAL_EXPERIENCE",
    KnowledgeSource.HEARSAY: "HEARSAY",
}
_HOURS_PER_DAY = 24
# A malformed parent chain must never hang the request.
_MAX_BREADCRUMB_DEPTH = 8


def _known_npcs(game_state: GameState) -> list[KnownNPC]:
    """Project each introduced NPC into a ``KnownNPC`` row, in sorted UUID order for a stable payload.

    Skips UUIDs whose card the NPC ticker has evicted since they were introduced.
    """
    npcs = (game_state.npcs.get(npc_uuid) for npc_uuid in sorted(game_state.player.known_npcs))
    return [
        KnownNPC(name=npc.name, occupation=npc.occupation, descriptor=npc.short_descriptor)
        for npc in npcs
        if npc is not None
    ]


def _learned_facts(game_state: GameState) -> list[RememberedFact]:
    """Project each remembered fact into a ``RememberedFact`` row, in sorted UUID order.

    Skips UUIDs whose graph node was dropped by a memory-preservation sweep.
    """
    graph = game_state.knowledge_graph
    nodes = (graph.get_node(fact_uuid) for fact_uuid in sorted(game_state.player.learned_facts))
    # Older saves put private bystander transcripts in the speaker's own journal.
    return [
        RememberedFact(text=node.text, source=_SOURCE_WIRE[node.source])
        for node in nodes
        if node is not None and not node.text.startswith("[overheard] ")
    ]


def _inventory_view(bag: Inventory) -> Inventory:
    """A closed container can change hands without revealing its contents."""
    return [
        entry.model_copy(
            update={
                "owner_id": None,
                "contents": _inventory_view(entry.contents)
                if isinstance(entry.item, PhysicalItem) and entry.item.container == "open"
                else [],
            }
        )
        for entry in bag
    ]


def build_character_info(game_state: GameState) -> CharacterInfo:
    """Build the ``CharacterInfo`` payload for the given game state."""
    player = game_state.player
    return CharacterInfo(
        name=player.name,
        appearance=player.appearance,
        physical_status=player.physical_status,
        inventory=_inventory_view(player.inventory),
        known_npcs=_known_npcs(game_state),
        recent_events=list(player.player_event_log),
        learned_facts=_learned_facts(game_state),
    )


def _location_node(location: Location) -> LocationNode:
    return LocationNode(id=str(location.uuid), name=location.name, location_type=location.location_type)


def _connections(game_state: GameState, current: Location) -> list[LocationNode]:
    """Resolve the current location's materialised neighbours, sorted by name."""
    neighbours = (game_state.locations.get(location_id) for location_id in current.connected_locations)
    nodes = [_location_node(neighbour) for neighbour in neighbours if neighbour is not None]
    return sorted(nodes, key=lambda node: node.name)


def _breadcrumb(game_state: GameState, current: Location) -> list[LocationNode]:
    """Return ``current``'s ancestors, outermost first; cycle- and depth-guarded."""
    ancestors: list[LocationNode] = []
    visited = {current.uuid}
    parent_id = current.parent_location_id
    while parent_id is not None and parent_id not in visited and len(ancestors) < _MAX_BREADCRUMB_DEPTH:
        parent = game_state.locations.get(parent_id)
        if parent is None:
            break
        visited.add(parent_id)
        ancestors.append(_location_node(parent))
        parent_id = parent.parent_location_id
    ancestors.reverse()
    return ancestors


def _map_view(game_state: GameState) -> MapView:
    """Build the map: current location plus neighbours and breadcrumb."""
    location_id = game_state.player.location_id
    current = game_state.locations.get(location_id) if location_id else None
    if current is None:
        return MapView(current=None, connections=[], breadcrumb=[])
    return MapView(
        current=_location_node(current),
        connections=_connections(game_state, current),
        breadcrumb=_breadcrumb(game_state, current),
    )


def _scene_person(game_state: GameState, scene_npc: SceneNPC) -> ScenePerson:
    """Project one scene NPC, routing all name-gating through ``label_for_player``.

    Falls back to the scene role when the ``SceneNPC`` has no generated card
    yet, so an un-materialised role still shows up as a stranger.
    """
    card = game_state.npcs.get(scene_npc.uuid) if scene_npc.uuid else None
    if card is None:
        return ScenePerson(label=scene_npc.role, role=scene_npc.role, known=False)
    return ScenePerson(
        label=card.label_for_player(game_state, scene_npc.role),
        role=scene_npc.role,
        known=scene_npc.uuid in game_state.player.known_npcs,
    )


def build_world_view(game_state: GameState) -> WorldView:
    """Build the ``WorldView`` payload for the given game state."""
    clock = game_state.game_clock
    scene = game_state.current_scene
    return WorldView(
        map=_map_view(game_state),
        people=[_scene_person(game_state, scene_npc) for scene_npc in scene.npcs_present] if scene else [],
        scene_number=game_state.scene_number if scene else None,
        clock=WorldClock(
            day=int(clock // _HOURS_PER_DAY) + 1,
            time_of_day=game_state.game_time,
            hour=int(clock % _HOURS_PER_DAY),
        ),
    )
