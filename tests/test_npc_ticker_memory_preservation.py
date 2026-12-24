"""Integration tests for KER-9: NPCTicker must preserve departing NPC memories.

These tests drive the full :meth:`cast.npc.ticker.NPCTicker.tick` path
and assert that session-canon memories witnessed by an evicted NPC
are propagated as hearsay to same-city non-witnesses via
:func:`knowledge.memory_preservation.preserve_departing_npc_memories`.
The pure function is unit-tested in
``tests/test_memory_preservation.py``; this file exercises the wiring.
"""

from __future__ import annotations

from uuid import UUID

import allure

from cast.npc.ticker import NPCTicker
from cast.schemas.turn_outputs import TurnOutputs
from knowledge.memory_preservation import _DEPARTURE_PROPAGATION_TAG
from knowledge.node import EdgeType
from models import game_state as _gs
from models import location as _loc
from models import npc_card as _npc
from models import scene as _scene
from models import setting as _setting
from tests._factories import make_game_state
from tests._memory_helpers import CITY_ID, MARKET_ID, MEMORY_TEXT, TAVERN_ID, add_session_memory, hearsay_nodes_at
from tests._uuid_helpers import make_uuid

GameState = _gs.GameState
Location = _loc.Location
NPCCard = _npc.NPCCard
Scene = _scene.Scene
SceneNPC = _scene.SceneNPC
Setting = _setting.Setting

pytestmark = [
    allure.epic("NPC Interaction"),
    allure.feature("NPC schedule ticker"),
    allure.story("Memory preservation"),
]

_BARTENDER_UUID = make_uuid("npc-bartender")
_BAKER_UUID = make_uuid("npc-baker")
_GUARD_UUID = make_uuid("npc-guard")
_SCHOLAR_UUID = make_uuid("npc-scholar")


def _make_city_state(game_time: str = "morning") -> GameState:
    """Build a game state with a 2-location Rome city for preservation tests."""
    gs = make_game_state()
    gs.game_time = game_time
    gs.locations[CITY_ID] = Location(
        name="Rome",
        location_type="city",
        parent_location_id=None,
    )
    gs.locations[TAVERN_ID] = Location(
        name="Tavern",
        location_type="building",
        parent_location_id=CITY_ID,
        npcs_present=[],
    )
    gs.locations[MARKET_ID] = Location(
        name="Market",
        location_type="building",
        parent_location_id=CITY_ID,
        npcs_present=[],
    )
    return gs


def _add_city_npc(
    gs: GameState,
    uuid: UUID,
    name: str,
    occupation: str,
    location_id: UUID,
) -> NPCCard:
    """Add an NPC anchored to a specific city-location and register it in the graph."""
    npc = NPCCard(name=name, occupation=occupation, location_id=location_id)
    npc.uuid = uuid
    gs.npcs[uuid] = npc
    gs.locations[location_id].npcs_present.append(uuid)
    gs.knowledge_graph.register_actor_node(uuid, label=name)
    return npc


def _set_scene_at(gs: GameState, location_id: UUID, *npc_uuids: UUID) -> Scene:
    scene = Scene(
        location_id=location_id,
        description=f"The {gs.locations[location_id].name}",
        npcs_present=[SceneNPC(role="npc", uuid=uid) for uid in npc_uuids],
    )
    gs.current_scene = scene
    return scene


@allure.title("Evicting a bartender propagates their session memory as hearsay for a same-city baker")
def test_bartender_eviction_creates_hearsay_for_other_city_npcs() -> None:
    gs = _make_city_state(game_time="morning")
    _add_city_npc(gs, _BARTENDER_UUID, "Marco", "bartender", TAVERN_ID)
    _add_city_npc(gs, _BAKER_UUID, "Bruno", "baker", MARKET_ID)
    _set_scene_at(gs, TAVERN_ID, _BARTENDER_UUID)
    add_session_memory(gs.knowledge_graph, _BARTENDER_UUID)

    NPCTicker(gs).tick(TurnOutputs())

    hearsay_at_market = hearsay_nodes_at(gs.knowledge_graph, MARKET_ID)
    assert len(hearsay_at_market) == 1
    hearsay = hearsay_at_market[0]
    assert hearsay.text == MEMORY_TEXT
    told_by_edges = [
        (target, edge_attrs)
        for _, target, edge_attrs in gs.knowledge_graph.digraph.out_edges(hearsay.uuid, data=True)
        if edge_attrs.get("edge_type") == EdgeType.TOLD_BY
    ]
    assert len(told_by_edges) == 1
    target_id, edge_attrs = told_by_edges[0]
    assert target_id == _BARTENDER_UUID
    assert edge_attrs.get("recipient_id") == _BAKER_UUID


@allure.title("An always-present NPC is never evicted, so no preservation runs and no tag is added")
def test_always_present_npc_never_triggers_preservation() -> None:
    gs = _make_city_state(game_time="morning")
    # Unknown occupation falls back to _ALWAYS_PRESENT so the ticker never evicts.
    _add_city_npc(gs, _SCHOLAR_UUID, "Seneca", "scholar", TAVERN_ID)
    _add_city_npc(gs, _BAKER_UUID, "Bruno", "baker", MARKET_ID)
    _set_scene_at(gs, TAVERN_ID, _SCHOLAR_UUID)
    memory = add_session_memory(gs.knowledge_graph, _SCHOLAR_UUID)

    NPCTicker(gs).tick(TurnOutputs())

    assert hearsay_nodes_at(gs.knowledge_graph, MARKET_ID) == []
    # The witness edge is never tagged because preservation never ran for this NPC.
    assert not gs.knowledge_graph.edge_has_flag(_SCHOLAR_UUID, memory.uuid, _DEPARTURE_PROPAGATION_TAG)


@allure.title("Multiple simultaneous departures propagate memories independently")
def test_multiple_simultaneous_departures() -> None:
    gs = _make_city_state(game_time="night")
    _add_city_npc(gs, _GUARD_UUID, "Lucia", "guard", TAVERN_ID)
    _add_city_npc(gs, _BAKER_UUID, "Bruno", "baker", TAVERN_ID)
    # Scholar is always-present so it never gets evicted and only serves as a recipient.
    _add_city_npc(gs, _SCHOLAR_UUID, "Seneca", "scholar", MARKET_ID)
    _set_scene_at(gs, TAVERN_ID, _GUARD_UUID, _BAKER_UUID)
    add_session_memory(gs.knowledge_graph, _GUARD_UUID, text="Lucia saw the player kick the chest.")
    add_session_memory(gs.knowledge_graph, _BAKER_UUID, text="Bruno heard the player insult the prefect.")

    NPCTicker(gs).tick(TurnOutputs())

    hearsay_at_market = hearsay_nodes_at(gs.knowledge_graph, MARKET_ID)
    assert len(hearsay_at_market) == 2
    texts = {node.text for node in hearsay_at_market}
    assert "Lucia saw the player kick the chest." in texts
    assert "Bruno heard the player insult the prefect." in texts
