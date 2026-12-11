"""Builders for the web API's ``CharacterInfo`` and ``WorldView`` payloads.

Both project player-facing fields of ``GameState`` into the stable DTOs exposed on
``GameSnapshot`` and ``ActionResponse``, so the service layer stays thin and the shape
of the dashboard panels lives next to the schemas in ``view_schemas.py``.

``CharacterInfo`` is the player's own state (inventory, known NPCs, learned facts);
``WorldView`` is the world around the player — current location, connected locations,
breadcrumb hierarchy, the people in the current scene, and the game clock. Only
``CharacterInfo`` routes a runtime enum (``KnowledgeSource``) to the wire; ``location_type``
is already a fixed slug set on the ``Location`` model and ``time_of_day`` is a derived label.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import Mapping

from knowledge.node import KnowledgeNode, KnowledgeSource
from models.game_state import GameState
from models.location import Location
from models.scene import SceneNPC

from interfaces.web.view_schemas import CharacterInfo, FactSource, KnownNPC, RememberedFact
from interfaces.web.view_schemas import LocationNode, MapView, ScenePerson, WorldClock, WorldView

# Explicit projection of the runtime enum to the wire Literal. Defined
# as a dict (rather than relying on ``enum.name`` matching the Literal
# by coincidence) so that adding a new ``KnowledgeSource`` member
# triggers a ``KeyError`` at build time instead of a pydantic
# validation error far from the cause. Wrapped in ``MappingProxyType``
# to keep it genuinely read-only at runtime.
_SOURCE_WIRE: Mapping[KnowledgeSource, FactSource] = MappingProxyType(
    {
        KnowledgeSource.FACT: "FACT",
        KnowledgeSource.RUMOR: "RUMOR",
        KnowledgeSource.PERSONAL_EXPERIENCE: "PERSONAL_EXPERIENCE",
        KnowledgeSource.HEARSAY: "HEARSAY",
    },
)


def _known_npcs(game_state: GameState) -> list[KnownNPC]:
    """Project each introduced NPC (by UUID) into a ``KnownNPC`` row.

    Iterates ``player.known_npcs`` in sorted UUID order so the payload
    is stable across requests — ``known_npcs`` is a ``set`` and
    :mod:`db.converters.player` persists it sorted, so readers already
    expect a deterministic projection. Skips UUIDs that no longer
    resolve to a card — cards can be evicted by the NPC ticker between
    turns while still appearing in ``player.known_npcs``.
    """
    rows: list[KnownNPC] = []
    for npc_uuid in sorted(game_state.player.known_npcs):
        npc = game_state.npcs.get(npc_uuid)
        if npc is None:
            continue
        rows.append(
            KnownNPC(
                name=npc.name,
                occupation=npc.occupation,
                descriptor=npc.short_descriptor,
            ),
        )
    return rows


def _fact_from_node(node: KnowledgeNode) -> RememberedFact:
    """Build a ``RememberedFact`` from a ``KnowledgeNode``."""
    return RememberedFact(text=node.text, source=_SOURCE_WIRE[node.source])


def _learned_facts(game_state: GameState) -> list[RememberedFact]:
    """Project each remembered fact UUID into a ``RememberedFact`` row.

    Iterates ``player.learned_facts`` in sorted UUID order for the same
    stability reason as ``_known_npcs``. Skips UUIDs that no longer
    resolve to a graph node — the graph can drop nodes during
    memory-preservation sweeps while their UUID is still listed in
    ``player.learned_facts``.
    """
    graph = game_state.knowledge_graph
    rows: list[RememberedFact] = []
    for fact_uuid in sorted(game_state.player.learned_facts):
        node = graph.get_node(fact_uuid)
        if node is None:
            continue
        rows.append(_fact_from_node(node))
    return rows


def build_character_info(game_state: GameState) -> CharacterInfo:
    """Build the ``CharacterInfo`` payload for the given game state."""
    player = game_state.player
    return CharacterInfo(
        name=player.name,
        appearance=player.appearance,
        physical_status=player.physical_status,
        inventory=list(player.inventory),
        known_npcs=_known_npcs(game_state),
        recent_events=list(player.player_event_log),
        learned_facts=_learned_facts(game_state),
    )


# Defensive caps for walking the location hierarchy — a malformed parent chain
# (cycle or absurd depth) must never hang the request.
_HOURS_PER_DAY = 24
_FIRST_DAY = 1
_MAX_BREADCRUMB_DEPTH = 8


def _location_node(location: Location) -> LocationNode:
    """Project a ``Location`` into a map node."""
    return LocationNode(
        id=str(location.uuid),
        name=location.name,
        location_type=location.location_type,
    )


def _connections(game_state: GameState, current: Location) -> list[LocationNode]:
    """Resolve the current location's neighbours, sorted by name.

    Skips connected UUIDs that no longer resolve to a materialised location
    (the same defensive discipline ``_known_npcs`` uses for evicted NPCs).
    """
    nodes: list[LocationNode] = []
    for loc_id in current.connected_locations:
        neighbour = game_state.locations.get(loc_id)
        if neighbour is not None:
            nodes.append(_location_node(neighbour))
    return sorted(nodes, key=lambda node: node.name)


def _breadcrumb(game_state: GameState, current: Location) -> list[LocationNode]:
    """Walk the parent chain from ``current`` outward, outermost first.

    Excludes ``current`` itself. Guards against cycles (a visited set) and
    pathological depth (``_MAX_BREADCRUMB_DEPTH``) so a malformed
    ``parent_location_id`` graph can never loop forever.
    """
    ancestors: list[LocationNode] = []
    visited = {current.uuid}
    parent_id = current.parent_location_id
    while parent_id is not None and len(ancestors) < _MAX_BREADCRUMB_DEPTH:
        if parent_id in visited:
            break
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


def _people(game_state: GameState) -> list[ScenePerson]:
    """Project the NPCs present in the current scene (empty when no scene)."""
    scene = game_state.current_scene
    if scene is None:
        return []
    return [_scene_person(game_state, scene_npc) for scene_npc in scene.npcs_present]


def build_world_view(game_state: GameState) -> WorldView:
    """Build the ``WorldView`` payload for the given game state."""
    clock = game_state.game_clock
    return WorldView(
        map=_map_view(game_state),
        people=_people(game_state),
        clock=WorldClock(
            day=int(clock // _HOURS_PER_DAY) + _FIRST_DAY,
            time_of_day=game_state.game_time,
            hour=int(clock % _HOURS_PER_DAY),
        ),
    )
