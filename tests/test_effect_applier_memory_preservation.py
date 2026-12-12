"""Regression tests: REMOVE_NPC must preserve session memories as hearsay.

These tests cover the hard-removal path
(:meth:`timeline.effect_applier._apply_remove_npc` —
deaths, forced moves) and assert that the departing NPC's
session-canon ``PERSONAL_EXPERIENCE`` memories survive eviction as
``HEARSAY`` for same-city non-witnesses, mirroring the soft-removal
:class:`cast.npc_ticker.NPCTicker` path. The pure-function unit
tests for the underlying primitive live in
``tests/test_memory_preservation.py``; this file exercises the
EffectApplier wiring at the consumer-side seam.
"""

from __future__ import annotations


import allure

from knowledge.node import EdgeType, KnowledgeSource
from knowledge.query import KnowledgeQueryEngine
from models.game_state import GameState
from models.npc_card import NPCCard
from tests._memory_helpers import (
    FORUM_ID,
    MARKET_ID,
    MEMORY_TEXT,
    TAVERN_ID,
    add_session_memory,
    build_rome_state,
    hearsay_nodes_at,
)
from tests._uuid_helpers import make_uuid
from timeline.effect_applier import EffectApplier
from timeline.event import EventEffect

pytestmark = [
    allure.epic("Game Timeline"),
    allure.feature("Effect application"),
    allure.story("Remove NPC"),
]

_VICTIM_ID = make_uuid("npc-victim")
_BAKER_ID = make_uuid("npc-baker")
_MERCHANT_ID = make_uuid("npc-merchant")


def _build_city_state() -> GameState:
    """Rome with the victim in the Tavern, the baker in the Market and the merchant in the Forum."""
    return build_rome_state(
        NPCCard(uuid=_VICTIM_ID, name="Marco", occupation="bartender", location_id=TAVERN_ID),
        NPCCard(uuid=_BAKER_ID, name="Bruno", occupation="baker", location_id=MARKET_ID),
        NPCCard(uuid=_MERCHANT_ID, name="Livia", occupation="merchant", location_id=FORUM_ID),
    )


@allure.title("REMOVE_NPC propagates the victim's session memory as HEARSAY for same-city non-witnesses")
def test_remove_npc_propagates_session_memory_as_hearsay() -> None:
    gs = _build_city_state()
    graph = gs.knowledge_graph
    add_session_memory(graph, _VICTIM_ID)

    EffectApplier(gs, graph).apply(
        EventEffect(effect_type="REMOVE_NPC", target_id=str(_VICTIM_ID), effect_data={}),
    )

    market_hearsay = hearsay_nodes_at(graph, MARKET_ID)
    forum_hearsay = hearsay_nodes_at(graph, FORUM_ID)
    assert len(market_hearsay) == 1
    assert len(forum_hearsay) == 1
    assert market_hearsay[0].text == MEMORY_TEXT
    assert forum_hearsay[0].text == MEMORY_TEXT


@allure.title("REMOVE_NPC tags the original memory so a re-removal does not duplicate hearsay")
def test_remove_npc_is_idempotent_when_called_twice() -> None:
    gs = _build_city_state()
    graph = gs.knowledge_graph
    add_session_memory(graph, _VICTIM_ID)

    applier = EffectApplier(gs, graph)
    applier.apply(EventEffect(effect_type="REMOVE_NPC", target_id=str(_VICTIM_ID), effect_data={}))
    applier.apply(EventEffect(effect_type="REMOVE_NPC", target_id=str(_VICTIM_ID), effect_data={}))

    assert len(hearsay_nodes_at(graph, MARKET_ID)) == 1
    assert len(hearsay_nodes_at(graph, FORUM_ID)) == 1


@allure.title("REMOVE_NPC writes a TOLD_BY edge from each hearsay node back to the removed NPC")
def test_remove_npc_hearsay_carries_told_by_provenance() -> None:
    gs = _build_city_state()
    graph = gs.knowledge_graph
    add_session_memory(graph, _VICTIM_ID)

    EffectApplier(gs, graph).apply(
        EventEffect(effect_type="REMOVE_NPC", target_id=str(_VICTIM_ID), effect_data={}),
    )

    market_hearsay = hearsay_nodes_at(graph, MARKET_ID)
    assert len(market_hearsay) == 1
    told_by_edges = [
        (target, edge_attrs)
        for _, target, edge_attrs in graph.digraph.out_edges(market_hearsay[0].uuid, data=True)
        if edge_attrs.get("edge_type") == EdgeType.TOLD_BY
    ]
    assert len(told_by_edges) == 1
    target_id, edge_attrs = told_by_edges[0]
    assert target_id == _VICTIM_ID
    assert edge_attrs.get("recipient_id") == _BAKER_ID


@allure.title("REMOVE_NPC propagated hearsay surfaces in the recipient's KnowledgeQueryEngine context")
def test_remove_npc_hearsay_surfaces_via_query_engine() -> None:
    """Consumer-side seam: the baker, at a different city location, must see the rumor."""
    gs = _build_city_state()
    graph = gs.knowledge_graph
    add_session_memory(graph, _VICTIM_ID)

    EffectApplier(gs, graph).apply(
        EventEffect(effect_type="REMOVE_NPC", target_id=str(_VICTIM_ID), effect_data={}),
    )

    baker_context = KnowledgeQueryEngine(graph).get_context_for_npc(gs.npcs[_BAKER_ID])
    assert "[Heard from someone] " in baker_context
    assert MEMORY_TEXT in baker_context


@allure.title("REMOVE_NPC on an NPC with no session memories still mutates state and creates no hearsay")
def test_remove_npc_with_no_memories_creates_no_hearsay() -> None:
    gs = _build_city_state()
    graph = gs.knowledge_graph

    EffectApplier(gs, graph).apply(
        EventEffect(effect_type="REMOVE_NPC", target_id=str(_VICTIM_ID), effect_data={}),
    )

    assert hearsay_nodes_at(graph, MARKET_ID) == []
    assert hearsay_nodes_at(graph, FORUM_ID) == []
    assert _VICTIM_ID not in gs.npcs


@allure.title("REMOVE_NPC for an NPC with no location_id is safe and creates no hearsay")
def test_remove_npc_without_location_does_not_raise() -> None:
    gs = _build_city_state()
    graph = gs.knowledge_graph
    drifter_id = make_uuid("npc-drifter")
    drifter = NPCCard(name="Drifter", occupation="vagrant", location_id=None)
    drifter.uuid = drifter_id
    gs.npcs[drifter_id] = drifter
    graph.register_actor_node(drifter_id, label="Drifter")

    # Without a location to anchor same-city scope, preservation is
    # skipped entirely — passing None to the rumor-scope walker would
    # incorrectly fan hearsay out to every top-level location.
    EffectApplier(gs, graph).apply(
        EventEffect(effect_type="REMOVE_NPC", target_id=str(drifter_id), effect_data={}),
    )

    assert drifter_id not in gs.npcs
    assert hearsay_nodes_at(graph, MARKET_ID) == []
    assert hearsay_nodes_at(graph, FORUM_ID) == []


@allure.title("REMOVE_NPC keeps the original WITNESSED memory node in the graph (re-entry safety)")
def test_remove_npc_does_not_delete_the_underlying_memory_node() -> None:
    gs = _build_city_state()
    graph = gs.knowledge_graph
    memory = add_session_memory(graph, _VICTIM_ID)

    EffectApplier(gs, graph).apply(
        EventEffect(effect_type="REMOVE_NPC", target_id=str(_VICTIM_ID), effect_data={}),
    )

    # The underlying personal-experience node is preserved; only the
    # NPC card is gone. The query engine surfaces the propagated rumor
    # for other NPCs (asserted in the surface test above).
    assert graph.get_node(memory.uuid) is not None


@allure.title("REMOVE_NPC fires preservation AND post-handler witness memory in one apply()")
def test_remove_npc_propagates_hearsay_alongside_post_handler_witness_memory() -> None:
    """Co-located NPC must witness the removal directly while distant NPCs hear about it.

    Locks in the ordering invariant: preservation runs BEFORE the
    mutation (so same-city non-witnesses get hearsay of the victim's
    prior memory) and ``emit_memory`` fires AFTER the mutation (so a
    co-located witness gets a fresh ``"... is no longer here"``
    PERSONAL_EXPERIENCE node). A future refactor that moves the
    preservation call below the mutation would silently lose the
    hearsay; this test catches that.
    """
    gs = _build_city_state()
    graph = gs.knowledge_graph
    # Add a co-located witness in the tavern alongside the victim.
    witness_id = make_uuid("npc-witness")
    witness = NPCCard(name="Cassia", occupation="bard", location_id=TAVERN_ID)
    witness.uuid = witness_id
    gs.npcs[witness_id] = witness
    gs.locations[TAVERN_ID].npcs_present.append(witness_id)
    graph.register_actor_node(witness_id, label="Cassia")
    add_session_memory(graph, _VICTIM_ID)

    EffectApplier(gs, graph).apply(
        EventEffect(effect_type="REMOVE_NPC", target_id=str(_VICTIM_ID), effect_data={}),
    )

    # Distant non-witnesses (baker at market, merchant at forum) see hearsay.
    assert len(hearsay_nodes_at(graph, MARKET_ID)) == 1
    assert len(hearsay_nodes_at(graph, FORUM_ID)) == 1
    # The co-located witness has NO hearsay copy at the tavern (they were there).
    assert hearsay_nodes_at(graph, TAVERN_ID) == []
    # The post-handler emit fires a fresh "Marco is no longer here"
    # PERSONAL_EXPERIENCE node WITNESSED by the co-located witness.
    witness_targets = {target for target, _ in graph.get_edges_from(witness_id)}
    new_witness_memories = [
        graph.get_node(target_id)
        for target_id in witness_targets
        if graph.get_node(target_id) is not None
        and graph.get_node(target_id).source == KnowledgeSource.PERSONAL_EXPERIENCE  # type: ignore[union-attr]
        and "no longer here" in (graph.get_node(target_id).text or "")  # type: ignore[union-attr]
    ]
    assert len(new_witness_memories) == 1
