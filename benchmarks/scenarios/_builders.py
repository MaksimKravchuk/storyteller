"""Seed-state builders shared by every benchmark scenario.

Each scenario used to hand-assemble the same pieces — an Ancient-Rome ``Setting``, a ``Location``, a
``Scene`` whose points of interest mirror it, pinned-UUID ``NPCCard`` objects and a ``GameState`` with
the player standing in the first location. They live here once so a scenario module only states what
is *different* about its stage: the prose, the cast and the clock.
"""

from __future__ import annotations

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from benchmarks.harness.types import EvidencePromptSpec, ScenarioState
from knowledge.graph import KnowledgeGraph
from knowledge.node import CanonSource, EdgeType, KnowledgeNode, KnowledgeScope, KnowledgeSource
from models import location as location_mod, setting as setting_mod, world_state as world_state_mod
from models.game_state import GameState, PlayerState
from models.npc_card import NPCCard
from models.scene import PointOfInterest, Scene, SceneNPC

SceneRoles = Sequence[tuple[str, UUID]]


@dataclass(frozen=True)
class Seed:
    """Everything :func:`seed_state` needs to assemble a scenario's opening ``GameState``.

    ``locations[0]`` is where the player starts. Every NPC in ``npcs`` is stored on the state and gets
    an actor node in the (fresh) knowledge graph, labelled ``"<name> (<occupation>)"``.
    """

    setting: setting_mod.Setting
    locations: Sequence[location_mod.Location]
    scene: Scene
    clock: float = 10.0
    game_time: str = "morning"
    npcs: Sequence[NPCCard] = ()
    player: PlayerState | None = None


def ask(scenario_brief: str, question: str, evidence_turn: int | None = None) -> EvidencePromptSpec:
    """Build the yes/no judge prompt for a ``judged`` element (``evidence_turn=None`` = whole run)."""
    return EvidencePromptSpec(scenario_brief=scenario_brief, question=question, evidence_turn=evidence_turn)


def rome_setting(summary: str) -> setting_mod.Setting:
    """Return the 1st-century-AD Rome setting every Roman scenario shares, with its own ``summary``."""
    return setting_mod.Setting(name="Ancient Rome", time_period="1st century AD", region="Italy", summary=summary)


def make_location(
    name: str,
    description: str,
    location_uuid: UUID | None = None,
    pois: Iterable[str] = (),
    **fields: Any,
) -> location_mod.Location:
    """Build a ``Location`` with one single-name POI per entry of ``pois`` (extra ``fields`` pass through).

    The UUID is pinned when ``location_uuid`` is given.
    """
    if pois:
        fields["points_of_interest"] = [PointOfInterest(names=[poi]) for poi in pois]
    location = location_mod.Location(name=name, description=description, **fields)
    if location_uuid is not None:
        location.uuid = location_uuid
    return location


def make_npc(npc_uuid: UUID, **fields: Any) -> NPCCard:
    """Build an ``NPCCard`` from ``fields`` and pin it to ``npc_uuid``."""
    npc = NPCCard(**fields)
    npc.uuid = npc_uuid
    return npc


def place_npc(npc: NPCCard, location: location_mod.Location, on_location: bool = True) -> NPCCard:
    """Point ``npc`` at ``location``; also list it in ``location.npcs_present`` unless told not to."""
    npc.location_id = location.uuid
    if on_location:
        location.add_npc(npc.uuid)
    return npc


def make_scene(
    location: location_mod.Location,
    description: str,
    ambient: str,
    time_of_day: str,
    roles: SceneRoles = (),
) -> Scene:
    """Build the opening ``Scene`` at ``location``: its POIs mirror the location, ``roles`` are (role, uuid)."""
    return Scene(
        location_id=location.uuid,
        description=description,
        npcs_present=[SceneNPC(role=role, uuid=npc_uuid) for role, npc_uuid in roles],
        points_of_interest=[PointOfInterest(names=list(poi.names)) for poi in location.points_of_interest],
        ambient_description=ambient,
        time_of_day=time_of_day,
    )


def seed_state(seed: Seed) -> ScenarioState:
    """Assemble a fresh ``ScenarioState`` (no events) from ``seed``."""
    graph = KnowledgeGraph()
    player = seed.player or PlayerState(
        name="Traveller",
        location_id=seed.locations[0].uuid,
        physical_status="healthy",
    )
    game_state = GameState(setting=seed.setting, knowledge_graph=graph, player=player)
    for location in seed.locations:
        game_state.locations[location.uuid] = location
    for npc in seed.npcs:
        game_state.npcs[npc.uuid] = npc
        graph.register_actor_node(npc.uuid, label="{0} ({1})".format(npc.name, npc.occupation))
    game_state.current_scene = seed.scene
    game_state.game_clock = seed.clock
    game_state.game_time = seed.game_time
    return ScenarioState(game_state=game_state, events=[])


def add_witnessed_fact(
    game_state: GameState,
    npc_uuid: UUID,
    text: str,
    location_id: UUID | None,
    tags: Iterable[str],
) -> None:
    """Add a LOCAL personal-experience fact to the graph, witnessed by ``npc_uuid``."""
    graph = game_state.knowledge_graph
    node = KnowledgeNode(
        text=text,
        scope=KnowledgeScope.LOCAL,
        source=KnowledgeSource.PERSONAL_EXPERIENCE,
        canon=CanonSource.SESSION,
        location_id=location_id,
        tags=list(tags),
    )
    graph.add_node(node)
    graph.add_edge(npc_uuid, node.uuid, EdgeType.WITNESSED)


def add_open_thread(
    game_state: GameState,
    description: str,
    category: world_state_mod.ThreadCategory,
    involved_npcs: Iterable[UUID] = (),
) -> None:
    """Append an open world thread introduced in the current scene."""
    game_state.world_state.threads.append(
        world_state_mod.WorldThread(
            description=description,
            category=category,
            introduced_scene=game_state.scene_number,
            involved_npcs=list(involved_npcs),
            status="open",
        ),
    )
