"""Tests for witness memories emitted when EventEffects mutate NPC state.

These exercise the graph-side behaviour added by KER-10. The older
field-level assertions in ``tests/test_effect_applier.py`` cover the
state mutations themselves and are intentionally left untouched.
"""

from __future__ import annotations

from uuid import UUID

import allure

from knowledge import graph as graph_mod, node as node_mod, query as query_mod
from models import (
    game_state as game_state_mod,
    location as location_mod,
    npc_card as npc_card_mod,
    setting as setting_mod,
)
from tests._uuid_helpers import make_uuid
from timeline import effect_applier as _ea, event as _ev, event_manager as _em
from timeline.effect_memory import EffectPreState, capture_pre_state, emit_memory

KnowledgeGraph = graph_mod.KnowledgeGraph
KnowledgeScope = node_mod.KnowledgeScope
KnowledgeSource = node_mod.KnowledgeSource
KnowledgeQueryEngine = query_mod.KnowledgeQueryEngine
GameState = game_state_mod.GameState
Location = location_mod.Location
NPCCard = npc_card_mod.NPCCard
Setting = setting_mod.Setting

EffectApplier = _ea.EffectApplier
EventEffect = _ev.EventEffect
GameEvent = _ev.GameEvent
EventManager = _em.EventManager

_LOC_1 = make_uuid("loc-1")
_LOC_2 = make_uuid("loc-2")


def _make_game_state() -> GameState:
    return GameState(
        setting=Setting(name="Rome", time_period="1 AD", region="Italy", summary=""),
        knowledge_graph=KnowledgeGraph(),
    )


def _register_witness(gs: GameState, witness: NPCCard, location_id: UUID) -> None:
    """Place ``witness`` at ``location_id`` and register their graph node."""
    gs.npcs[witness.uuid] = witness
    gs.locations[location_id].add_npc(witness.uuid)
    gs.knowledge_graph.register_actor_node(witness.uuid, label=witness.name)


def _populate_co_located_pair(
    gs: GameState,
    target: NPCCard,
    witness: NPCCard,
    location_id: UUID,
) -> None:
    """Place ``target`` and ``witness`` in the same location and register the witness."""
    gs.npcs[target.uuid] = target
    gs.locations[location_id] = Location(name="Forum")
    gs.locations[location_id].add_npc(target.uuid)
    _register_witness(gs, witness, location_id)


@allure.epic("Game Timeline")
@allure.feature("Effect-side graph writes")
class TestDeathMemoryPropagation:
    @allure.story("Change status → death")
    @allure.title("CHANGE_STATUS=dead via EventManager creates a witness memory referencing the death")
    def test_scheduled_death_creates_witness_memory(self):
        target = NPCCard(name="Marcus", occupation="guard", location_id=_LOC_1)
        witness = NPCCard(name="Livia", occupation="baker", location_id=_LOC_1)
        gs = _make_game_state()
        _populate_co_located_pair(gs, target, witness, _LOC_1)

        mgr = EventManager(gs, gs.knowledge_graph)
        mgr.schedule(
            GameEvent(
                name="Guard falls",
                scheduled_at=0,
                duration=1,
                effects=[
                    EventEffect(
                        effect_type="CHANGE_STATUS",
                        target_id=target.uuid,
                        effect_data={"npc_id": target.uuid, "status": "dead"},
                    ),
                ],
            ),
        )
        mgr.advance_time(2.0)

        memories = KnowledgeQueryEngine(gs.knowledge_graph).get_memories_held_by(witness.uuid)
        assert memories, "co-located NPC should have witnessed the death"
        assert any("died" in mem.text.lower() for mem in memories)
        assert all(mem.source == KnowledgeSource.PERSONAL_EXPERIENCE for mem in memories)

    @allure.story("Change status → death")
    @allure.title("CHANGE_STATUS=dead also emits a CITY-scope rumor so distant NPCs can learn of it")
    def test_death_emits_city_scope_rumor(self):
        target = NPCCard(name="Marcus", occupation="guard", location_id=_LOC_1)
        witness = NPCCard(name="Livia", occupation="baker", location_id=_LOC_1)
        gs = _make_game_state()
        _populate_co_located_pair(gs, target, witness, _LOC_1)

        EffectApplier(gs, gs.knowledge_graph).apply(
            EventEffect(
                effect_type="CHANGE_STATUS",
                target_id=target.uuid,
                effect_data={"npc_id": target.uuid, "status": "dead"},
            ),
        )

        city_rumors = [
            node
            for node in gs.knowledge_graph.all_nodes()
            if node.scope == KnowledgeScope.CITY and node.source == KnowledgeSource.RUMOR
        ]
        assert len(city_rumors) == 1
        assert "died" in city_rumors[0].text.lower()


@allure.epic("Game Timeline")
@allure.feature("Effect-side graph writes")
class TestItemMemoryPropagation:
    @allure.story("Remove item")
    @allure.title("REMOVE_ITEM via EventManager leaves a witness memory referencing the lost item")
    def test_scheduled_item_loss_creates_witness_memory(self):
        target = NPCCard(
            name="Marcus",
            occupation="guard",
            location_id=_LOC_1,
            inventory=["sword"],
        )
        witness = NPCCard(name="Livia", occupation="baker", location_id=_LOC_1)
        gs = _make_game_state()
        _populate_co_located_pair(gs, target, witness, _LOC_1)

        mgr = EventManager(gs, gs.knowledge_graph)
        mgr.schedule(
            GameEvent(
                name="Theft",
                scheduled_at=0,
                duration=1,
                effects=[
                    EventEffect(
                        effect_type="REMOVE_ITEM",
                        target_id=target.uuid,
                        effect_data={"npc_id": target.uuid, "item": "sword"},
                    ),
                ],
            ),
        )
        mgr.advance_time(2.0)

        memories = KnowledgeQueryEngine(gs.knowledge_graph).get_memories_held_by(witness.uuid)
        assert memories, "co-located NPC should have witnessed the item loss"
        assert any("sword" in mem.text.lower() for mem in memories)


@allure.epic("Game Timeline")
@allure.feature("Effect-side graph writes")
class TestMoveNpcMemory:
    @allure.story("Move NPC")
    @allure.title("MOVE_NPC records a departure memory for the NPCs left behind at the origin")
    def test_departure_recorded_for_origin_witnesses(self):
        target = NPCCard(name="Marcus", occupation="guard", location_id=_LOC_1)
        witness = NPCCard(name="Livia", occupation="baker", location_id=_LOC_1)
        gs = _make_game_state()
        _populate_co_located_pair(gs, target, witness, _LOC_1)
        gs.locations[_LOC_2] = Location(name="Market")

        EffectApplier(gs, gs.knowledge_graph).apply(
            EventEffect(
                effect_type="MOVE_NPC",
                target_id=target.uuid,
                effect_data={"npc_id": target.uuid, "to_location_id": str(_LOC_2)},
            ),
        )

        memories = KnowledgeQueryEngine(gs.knowledge_graph).get_memories_held_by(witness.uuid)
        assert memories, "origin witness should have a departure memory"
        assert any("departed" in mem.text.lower() for mem in memories)


@allure.epic("Game Timeline")
@allure.feature("Effect-side graph writes")
class TestSharedCanonicalWitnessNode:
    """Co-located bystanders must share one ``PERSONAL_EXPERIENCE`` node.

    Locks the sub-linear contract on the EffectApplier's witness
    writer: a single effect with N co-located witnesses adds 1 node
    + N WITNESSED edges, and ``KnowledgeQueryEngine.get_memories_held_by``
    surfaces the same canonical UUID for each witness.
    """

    @allure.story("Co-witness sharing")
    @allure.title("Two co-located witnesses of an effect share one PERSONAL_EXPERIENCE node + 2 WITNESSED edges")
    def test_two_co_witnesses_share_one_personal_node(self):
        target = NPCCard(name="Marcus", occupation="guard", location_id=_LOC_1)
        first_witness = NPCCard(name="Livia", occupation="baker", location_id=_LOC_1)
        second_witness = NPCCard(name="Cassia", occupation="bard", location_id=_LOC_1)
        gs = _make_game_state()
        _populate_co_located_pair(gs, target, first_witness, _LOC_1)
        _register_witness(gs, second_witness, _LOC_1)

        EffectApplier(gs, gs.knowledge_graph).apply(
            EventEffect(
                effect_type="ADD_ITEM",
                target_id=target.uuid,
                effect_data={"npc_id": target.uuid, "item": "coin"},
            ),
        )

        engine = KnowledgeQueryEngine(gs.knowledge_graph)
        first_memories = engine.get_memories_held_by(first_witness.uuid)
        second_memories = engine.get_memories_held_by(second_witness.uuid)
        assert len(first_memories) == 1
        assert first_memories[0].source == KnowledgeSource.PERSONAL_EXPERIENCE
        assert [mem.uuid for mem in second_memories] == [first_memories[0].uuid]


@allure.epic("Game Timeline")
@allure.feature("Effect-side graph writes")
class TestMemorySilencing:
    @allure.story("No spurious writes")
    @allure.title("Effects without co-located witnesses emit no LOCAL-scope graph memories")
    def test_no_memory_when_target_is_alone(self):
        target = NPCCard(name="Marcus", occupation="guard", location_id=_LOC_1)
        gs = _make_game_state()
        gs.npcs[target.uuid] = target
        gs.locations[_LOC_1] = Location(name="Forum")
        gs.locations[_LOC_1].add_npc(target.uuid)

        EffectApplier(gs, gs.knowledge_graph).apply(
            EventEffect(
                effect_type="ADD_ITEM",
                target_id=target.uuid,
                effect_data={"npc_id": target.uuid, "item": "coin"},
            ),
        )

        assert gs.knowledge_graph.all_nodes() == []

    @allure.story("No spurious writes")
    @allure.title("ADD_KNOWLEDGE does not double-write a memory (handler already writes the graph node)")
    def test_add_knowledge_is_not_double_written(self):
        gs = _make_game_state()
        gs.locations[_LOC_1] = Location(name="Forum")

        EffectApplier(gs, gs.knowledge_graph).apply(
            EventEffect(
                effect_type="ADD_KNOWLEDGE",
                target_id="",
                effect_data={"content": "The bridge has collapsed", "scope": "city"},
            ),
        )

        nodes = gs.knowledge_graph.all_nodes()
        assert len(nodes) == 1


_LOC = make_uuid("loc-1")


_TARGET = make_uuid("npc-target")


_NAME = "Marcus"


_CLOCK = 7.0


def _bare_state() -> GameState:
    return GameState(
        setting=Setting(name="Rome", time_period="1 AD", region="Italy", summary=""),
        knowledge_graph=KnowledgeGraph(),
    )


def _state_with_target_only() -> GameState:
    """Target alone at _LOC — no co-located witnesses."""
    state = _bare_state()
    location = Location(name="Forum")
    location.uuid = _LOC
    location.npcs_present = [_TARGET]
    state.locations[_LOC] = location
    return state


def _effect(effect_type: str, **effect_data) -> EventEffect:
    return EventEffect(effect_type=effect_type, target_id=str(_TARGET), effect_data=effect_data)


def _pre() -> EffectPreState:
    return EffectPreState(npc_id=_TARGET, npc_name=_NAME, location_id=_LOC)


@allure.epic("Game Timeline")
@allure.feature("Effect memory emission")
class TestEmitMemoryScopeAndGuards:
    @allure.story("Death rumor")
    @allure.title("A death with no co-located witness still emits the CITY-scope rumor")
    def test_death_alone_emits_city_rumor(self):
        # Pins `if not witness_ids and scope == LOCAL: return` — death is CITY, so it must NOT return.
        state = _state_with_target_only()
        emit_memory(state, state.knowledge_graph, _effect("CHANGE_STATUS", status="dead"), _pre())

        rumors = [node for node in state.knowledge_graph.all_nodes() if node.scope == KnowledgeScope.CITY]
        assert len(rumors) == 1
        assert rumors[0].text == "Marcus died"

    @allure.story("Local silence")
    @allure.title("A non-fatal status change with no witness emits nothing (LOCAL scope, no listeners)")
    def test_non_fatal_change_alone_is_silent(self):
        # Pins `etype == CHANGE_STATUS and stat == dead` (the `and`): wounded must stay LOCAL → silent.
        state = _state_with_target_only()
        emit_memory(state, state.knowledge_graph, _effect("CHANGE_STATUS", status="wounded"), _pre())

        assert state.knowledge_graph.all_nodes() == []

    @allure.story("Node fields")
    @allure.title("The emitted node carries the pre-state location and the current game clock")
    def test_node_carries_location_and_time(self):
        state = _state_with_target_only()
        state.game_clock = _CLOCK
        emit_memory(state, state.knowledge_graph, _effect("CHANGE_STATUS", status="dead"), _pre())

        rumor = next(node for node in state.knowledge_graph.all_nodes() if node.scope == KnowledgeScope.CITY)
        assert rumor.location_id == _LOC
        assert rumor.timestamp == _CLOCK


@allure.epic("Game Timeline")
@allure.feature("Effect memory pre-state")
class TestCapturePreState:
    @allure.story("NPC resolution")
    @allure.title("capture_pre_state resolves the NPC via the effect_data npc_id, not target_id")
    def test_resolves_via_npc_id_key(self):
        # target_id points at a non-existent NPC; the real NPC lives under the npc_id key.
        state = _bare_state()
        npc = NPCCard(name=_NAME, occupation="guard", location_id=_LOC)
        npc.uuid = _TARGET
        state.npcs[_TARGET] = npc
        effect = EventEffect(
            effect_type="CHANGE_STATUS",
            target_id=str(make_uuid("nonexistent")),
            effect_data={"npc_id": str(_TARGET), "status": "dead"},
        )

        pre = capture_pre_state(state, effect)

        assert pre.npc_id == _TARGET
        assert pre.npc_name == _NAME
        assert pre.location_id == _LOC

    @allure.story("NPC resolution")
    @allure.title("capture_pre_state returns an empty pre-state when the NPC cannot be found")
    def test_empty_when_npc_missing(self):
        pre = capture_pre_state(_bare_state(), _effect("CHANGE_STATUS", status="dead"))
        assert pre.npc_id is None
