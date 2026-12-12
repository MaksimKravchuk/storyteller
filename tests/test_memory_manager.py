"""Tests for knowledge.memory — MemoryManager.summarize_interaction / create_memory_from_event."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock
from uuid import UUID

import allure
import pytest

from db.repo_loader import _hydrate_scene_action_log
from knowledge import graph as graph_mod, memory as memory_mod, node as node_mod, query as query_mod
from llm.message import LLMResponse
from models.game_state import PlayerState
from models.scene_action_log import ActorKind
from tests._uuid_helpers import make_uuid

KnowledgeGraph = graph_mod.KnowledgeGraph
MemoryEvent = memory_mod.MemoryEvent
MemoryEventResult = memory_mod.MemoryEventResult
MemoryManager = memory_mod.MemoryManager
record_player_learned_fact = memory_mod.record_player_learned_fact
CanonSource = node_mod.CanonSource
EdgeType = node_mod.EdgeType
KnowledgeNode = node_mod.KnowledgeNode
KnowledgeScope = node_mod.KnowledgeScope
KnowledgeSource = node_mod.KnowledgeSource
KnowledgeQueryEngine = query_mod.KnowledgeQueryEngine

_SUMMARY_TEXT = "The merchant now trusts the traveller and shared a rumour."
_EVENT_DESCRIPTION = "A ceremonial explosion rocked the agora."
_LOCATION_ID = make_uuid("loc-agora")
_W1 = make_uuid("w1")
_W2 = make_uuid("w2")
_UNKNOWN_NPC = make_uuid("unknown-npc-uuid")
_MARCUS = make_uuid("npc-marcus")


def _make_manager() -> tuple[MemoryManager, KnowledgeGraph, AsyncMock]:
    graph = KnowledgeGraph()
    llm = AsyncMock()
    llm.send_message = AsyncMock(
        return_value=LLMResponse(body=_SUMMARY_TEXT, model="stub", usage={}),
    )
    return MemoryManager(graph=graph, llm_client=llm), graph, llm


def _seed_npc_node(graph: KnowledgeGraph) -> UUID:
    npc_node = KnowledgeNode(
        text="Marcus the legionary",
        scope=KnowledgeScope.LOCAL,
        source=KnowledgeSource.FACT,
    )
    return graph.add_node(npc_node)


@allure.epic("Memory & Persistence")
@allure.feature("Memory manager")
@allure.story("summarize_interactions_batch")
@allure.title("summarize_interactions_batch creates a memory node and links it to an existing NPC with WITNESSED")
@pytest.mark.asyncio
async def test_summarize_batch_links_to_existing_npc() -> None:
    """When the NPC is already in the graph, a WITNESSED edge is added from NPC to the memory."""
    manager, graph, llm = _make_manager()
    npc_id = _seed_npc_node(graph)

    await manager.summarize_interactions_batch([(npc_id, "player: hi\nnpc: hello")])

    memory_nodes = [n for n in graph.all_nodes() if n.source == KnowledgeSource.PERSONAL_EXPERIENCE]
    assert len(memory_nodes) == 1
    node = memory_nodes[0]
    assert node.text == _SUMMARY_TEXT
    assert node.scope == KnowledgeScope.LOCAL
    assert node.source == KnowledgeSource.PERSONAL_EXPERIENCE
    assert node.canon == CanonSource.SESSION
    edges = graph.get_edges_from(npc_id)
    assert len(edges) == 1
    target_id, edge_type = edges[0]
    assert target_id == node.uuid
    assert edge_type == EdgeType.WITNESSED
    llm.send_message.assert_awaited_once()


@allure.epic("Memory & Persistence")
@allure.feature("Memory manager")
@allure.story("summarize_interactions_batch")
@allure.title("summarize_interactions_batch still creates a node when the npc_id is missing from the graph")
@pytest.mark.asyncio
async def test_summarize_batch_no_edge_when_npc_missing() -> None:
    """With an unknown npc_id, the node is added but no edge is created."""
    manager, graph, _ = _make_manager()
    await manager.summarize_interactions_batch([(_UNKNOWN_NPC, "whatever")])
    nodes = graph.all_nodes()
    assert len(nodes) == 1
    assert graph.get_edges_from(_UNKNOWN_NPC) == []


@allure.epic("Memory & Persistence")
@allure.feature("Memory manager")
@allure.story("summarize_interactions_batch")
@allure.title("summarize_interactions_batch creates a WITNESSED edge that is queryable via get_memories_held_by")
@pytest.mark.asyncio
async def test_summarize_batch_creates_witnessed_edge_and_is_queryable() -> None:
    """Register an NPC via register_actor_node, summarise an interaction, then query it back."""
    manager, graph, _ = _make_manager()
    npc_id = _MARCUS
    graph.register_actor_node(npc_id, label="Marcus (legionary)")

    await manager.summarize_interactions_batch(
        [(npc_id, "Player: greetings\nMarcus: hail")],
        game_time=3.0,
    )

    edges = graph.get_edges_from(npc_id)
    assert len(edges) == 1
    node_id, edge_type = edges[0]
    assert edge_type == EdgeType.WITNESSED

    engine = KnowledgeQueryEngine(graph)
    memories = engine.get_memories_held_by(npc_id)
    assert len(memories) == 1
    assert memories[0].uuid == node_id
    assert memories[0].text == _SUMMARY_TEXT


@allure.epic("Memory & Persistence")
@allure.feature("Memory manager")
@allure.story("summarize_interactions_batch")
@allure.title("summarize_interactions_batch tags every produced memory node with the supplied location_id")
@pytest.mark.asyncio
async def test_summarize_batch_propagates_location_id() -> None:
    """Dialogue summary memories must carry location_id like memories from create_memory_from_event."""
    manager, graph, _ = _make_manager()
    npc_id = _seed_npc_node(graph)

    await manager.summarize_interactions_batch(
        [(npc_id, "Player: greetings\nMarcus: hail")],
        location_id=_LOCATION_ID,
    )

    memory_nodes = [n for n in graph.all_nodes() if n.source == KnowledgeSource.PERSONAL_EXPERIENCE]
    assert len(memory_nodes) == 1
    assert memory_nodes[0].location_id == _LOCATION_ID


@allure.epic("Memory & Persistence")
@allure.feature("Memory manager")
@allure.story("create_memory_from_event")
@allure.title("create_memory_from_event at LOCAL scope creates ONE shared PERSONAL_EXPERIENCE node + N WITNESSED edges")
@pytest.mark.asyncio
async def test_create_memory_local_scope_shares_one_canonical_node() -> None:
    """LOCAL scope: one ``PERSONAL_EXPERIENCE`` node + N witness edges.

    Locks in the sub-linear broadcast contract: with 2 co-witnesses
    the graph gains exactly 1 memory node, not 2 near-duplicates.
    Both witnesses still surface the canonical node via
    ``personal_memories_for`` because it's the same target on both
    edges.
    """
    manager, graph, _ = _make_manager()
    witness_ids = [_W1, _W2]

    result = await manager.create_memory_from_event(
        MemoryEvent(
            event_description=_EVENT_DESCRIPTION,
            witness_ids=witness_ids,
            scope=KnowledgeScope.LOCAL,
            location_id=_LOCATION_ID,
        ),
    )

    assert result.all_ids == (result.canonical_id,)
    assert result.canonical_id is not None
    canonical = graph.get_node(result.canonical_id)
    assert canonical is not None
    assert canonical.source == KnowledgeSource.PERSONAL_EXPERIENCE
    assert canonical.scope == KnowledgeScope.LOCAL
    assert canonical.canon == CanonSource.SESSION
    assert canonical.location_id == _LOCATION_ID
    for witness_id in witness_ids:
        edges = graph.get_edges_from(witness_id)
        assert (result.canonical_id, EdgeType.WITNESSED) in edges


@allure.epic("Memory & Persistence")
@allure.feature("Memory manager")
@allure.story("create_memory_from_event")
@allure.title(
    "create_memory_from_event at LOCAL scope with no witnesses returns an empty result with canonical_id=None"
)
@pytest.mark.asyncio
async def test_create_memory_local_scope_no_witnesses_returns_empty_result() -> None:
    """Empty witness list returns no node ids and no canonical id."""
    manager, _graph, _ = _make_manager()

    result = await manager.create_memory_from_event(
        MemoryEvent(
            event_description=_EVENT_DESCRIPTION,
            witness_ids=[],
            scope=KnowledgeScope.LOCAL,
            location_id=_LOCATION_ID,
        ),
    )

    assert result.canonical_id is None
    assert result.all_ids == ()


@allure.epic("Memory & Persistence")
@allure.feature("Memory manager")
@allure.story("create_memory_from_event")
@allure.title("create_memory_from_event at CITY scope writes one RUMOR + one shared PERSONAL_EXPERIENCE node")
@pytest.mark.asyncio
async def test_create_memory_city_scope_canonical_is_broadcast_rumor() -> None:
    """CITY scope: ``canonical_id`` is the broadcast RUMOR; co-witnesses share one personal node."""
    manager, graph, _ = _make_manager()
    witness_ids = [_W1, _W2]

    result = await manager.create_memory_from_event(
        MemoryEvent(
            event_description=_EVENT_DESCRIPTION,
            witness_ids=witness_ids,
            scope=KnowledgeScope.CITY,
            location_id=_LOCATION_ID,
        ),
    )

    assert len(result.all_ids) == 2
    assert result.canonical_id is not None
    canonical_node = graph.get_node(result.canonical_id)
    assert canonical_node is not None
    assert canonical_node.scope == KnowledgeScope.CITY
    assert canonical_node.source == KnowledgeSource.RUMOR
    assert canonical_node.canon == CanonSource.SESSION
    assert canonical_node.location_id == _LOCATION_ID
    personal_ids = [node_id for node_id in result.all_ids if node_id != result.canonical_id]
    assert len(personal_ids) == 1
    personal_id = personal_ids[0]
    personal = graph.get_node(personal_id)
    assert personal is not None
    assert personal.source == KnowledgeSource.PERSONAL_EXPERIENCE
    assert personal.scope == KnowledgeScope.LOCAL
    assert personal.canon == CanonSource.SESSION
    for witness_id in witness_ids:
        target_ids = [tgt for tgt, _ in graph.get_edges_from(witness_id)]
        assert personal_id in target_ids


@allure.epic("Memory & Persistence")
@allure.feature("Memory manager")
@allure.story("create_memory_from_event")
@allure.title("create_memory_from_event at WORLD scope marks the broadcast canonical node as a FACT")
@pytest.mark.asyncio
async def test_create_memory_world_scope_uses_fact_source() -> None:
    """WORLD scope: the canonical broadcast node uses KnowledgeSource.FACT, not RUMOR."""
    manager, graph, _ = _make_manager()
    result = await manager.create_memory_from_event(
        MemoryEvent(
            event_description=_EVENT_DESCRIPTION,
            witness_ids=[_W1],
            scope=KnowledgeScope.WORLD,
            location_id=_LOCATION_ID,
        ),
    )
    assert result.canonical_id is not None
    fact_node = graph.get_node(result.canonical_id)
    assert fact_node is not None
    assert fact_node.scope == KnowledgeScope.WORLD
    assert fact_node.source == KnowledgeSource.FACT
    assert fact_node.canon == CanonSource.SESSION


@allure.epic("Memory & Persistence")
@allure.feature("Memory manager")
@allure.story("create_memory_from_event")
@allure.title("create_memory_from_event propagates location_id to every node it creates")
@pytest.mark.asyncio
async def test_create_memory_propagates_location_id() -> None:
    """Every created node — broadcast and shared personal — must carry the supplied location_id."""
    manager, graph, _ = _make_manager()
    result = await manager.create_memory_from_event(
        MemoryEvent(
            event_description=_EVENT_DESCRIPTION,
            witness_ids=[_W1, _W2],
            scope=KnowledgeScope.REGION,
            location_id=_LOCATION_ID,
        ),
    )
    assert len(result.all_ids) == 2
    for node_id in result.all_ids:
        node = graph.get_node(node_id)
        assert node is not None
        assert node.location_id == _LOCATION_ID


@allure.epic("Memory & Persistence")
@allure.feature("Memory manager")
@allure.story("create_memory_from_event")
@allure.title("create_memory_from_event stamps the supplied salience on every node it creates")
@pytest.mark.asyncio
async def test_create_memory_stamps_salience_on_all_nodes() -> None:
    """The broadcast node and the shared personal node share the same salience."""
    manager, graph, _ = _make_manager()
    result = await manager.create_memory_from_event(
        MemoryEvent(
            event_description=_EVENT_DESCRIPTION,
            witness_ids=[_W1, _W2],
            scope=KnowledgeScope.CITY,
            location_id=_LOCATION_ID,
            salience=0.85,
        ),
    )
    assert len(result.all_ids) == 2
    for node_id in result.all_ids:
        node = graph.get_node(node_id)
        assert node is not None
        assert node.salience == pytest.approx(0.85)


@allure.epic("Memory & Persistence")
@allure.feature("Memory manager")
@allure.story("summarize_interactions_batch")
@allure.title("summarize_interactions_batch stamps the supplied salience on the produced memory node")
@pytest.mark.asyncio
async def test_summarize_batch_stamps_salience() -> None:
    """Retaliation/dialogue paths each pick a different preset; the manager honours it verbatim."""
    manager, graph, _ = _make_manager()
    npc_id = _seed_npc_node(graph)

    await manager.summarize_interactions_batch(
        [(npc_id, "[retaliation] Player: stop\nMarcus: never")],
        salience=0.85,
    )

    memory_nodes = [n for n in graph.all_nodes() if n.source == KnowledgeSource.PERSONAL_EXPERIENCE]
    assert len(memory_nodes) == 1
    assert memory_nodes[0].salience == pytest.approx(0.85)


@allure.epic("Memory & Persistence")
@allure.feature("Memory manager")
@allure.story("record_player_learned_fact")
@allure.title("record_player_learned_fact stores the explicit canonical UUID even when it is not all_ids[0]")
def test_record_player_learned_fact_uses_canonical_not_first() -> None:
    """The canonical UUID is recorded regardless of its position inside ``all_ids``."""
    player = PlayerState(name="Player")
    canonical = make_uuid("canonical-broadcast")
    other = make_uuid("personal-witness")
    result = MemoryEventResult(canonical_id=canonical, all_ids=(other, canonical))

    record_player_learned_fact(player, result.canonical_id)

    assert player.learned_facts == {canonical}


@allure.epic("Memory & Persistence")
@allure.feature("Memory manager")
@allure.story("record_player_learned_fact")
@allure.title("record_player_learned_fact is a no-op when canonical_id is None")
def test_record_player_learned_fact_noop_on_none() -> None:
    """``canonical_id=None`` must not pollute ``learned_facts``."""
    player = PlayerState(name="Player")
    record_player_learned_fact(player, None)
    assert player.learned_facts == set()


@allure.epic("Memory & Persistence")
@allure.feature("Memory manager")
@allure.story("summarize_interactions_batch")
@allure.title("near-duplicate dialogue summary for the same NPC is skipped on write")
@pytest.mark.asyncio
async def test_summarize_batch_skips_near_duplicate_for_same_npc() -> None:
    """Two interactions producing near-identical summaries yield only one PERSONAL_EXPERIENCE node."""
    graph = KnowledgeGraph()
    llm = AsyncMock()
    llm.send_message = AsyncMock(
        side_effect=[
            LLMResponse(body="The merchant trusts the traveller and shares a rumour.", model="stub", usage={}),
            LLMResponse(body="The merchant now trusts the traveller and shared a rumour.", model="stub", usage={}),
        ],
    )
    manager = MemoryManager(graph=graph, llm_client=llm)
    npc_id = _MARCUS
    graph.register_actor_node(npc_id, label="Marcus")

    await manager.summarize_interactions_batch([(npc_id, "first chat")])
    await manager.summarize_interactions_batch([(npc_id, "second chat")])

    engine = KnowledgeQueryEngine(graph)
    memories = engine.get_memories_held_by(npc_id)
    assert len(memories) == 1
    assert memories[0].text == "The merchant trusts the traveller and shares a rumour."


@allure.epic("Memory & Persistence")
@allure.feature("Memory manager")
@allure.story("summarize_interactions_batch")
@allure.title("dissimilar dialogue summaries for the same NPC are kept as distinct memories")
@pytest.mark.asyncio
async def test_summarize_batch_keeps_dissimilar_memories() -> None:
    """Different topics must not collapse — Jaccard threshold must be strict enough to keep them."""
    graph = KnowledgeGraph()
    llm = AsyncMock()
    llm.send_message = AsyncMock(
        side_effect=[
            LLMResponse(body="The merchant trusts the traveller and shares a rumour.", model="stub", usage={}),
            LLMResponse(body="Marcus dislikes the player after the brawl in the tavern.", model="stub", usage={}),
        ],
    )
    manager = MemoryManager(graph=graph, llm_client=llm)
    npc_id = _MARCUS
    graph.register_actor_node(npc_id, label="Marcus")

    await manager.summarize_interactions_batch([(npc_id, "chat one")])
    await manager.summarize_interactions_batch([(npc_id, "chat two")])

    engine = KnowledgeQueryEngine(graph)
    memories = engine.get_memories_held_by(npc_id)
    assert len(memories) == 2


@allure.epic("Memory & Persistence")
@allure.feature("Memory manager")
@allure.story("summarize_interactions_batch")
@allure.title("summaries with high token overlap but below the dedup threshold are kept distinct")
@pytest.mark.asyncio
async def test_summarize_batch_keeps_high_similarity_below_threshold() -> None:
    """Pin the Jaccard cutoff: 8/14≈0.57 overlap must stay below the 0.65 threshold.

    Without this, dropping ``_DEDUP_JACCARD_THRESHOLD`` toward 0.5 would silently
    start collapsing distinct topics and only the existing near-zero-overlap test
    would still pass.
    """
    graph = KnowledgeGraph()
    llm = AsyncMock()
    llm.send_message = AsyncMock(
        side_effect=[
            LLMResponse(
                body="alpha beta gamma delta epsilon zeta eta theta iota kappa lambda",
                model="stub",
                usage={},
            ),
            LLMResponse(
                body="alpha beta gamma delta epsilon zeta eta theta mu nu xi",
                model="stub",
                usage={},
            ),
        ],
    )
    manager = MemoryManager(graph=graph, llm_client=llm)
    npc_id = _MARCUS
    graph.register_actor_node(npc_id, label="Marcus")

    await manager.summarize_interactions_batch([(npc_id, "chat one")])
    await manager.summarize_interactions_batch([(npc_id, "chat two")])

    engine = KnowledgeQueryEngine(graph)
    assert len(engine.get_memories_held_by(npc_id)) == 2


@allure.epic("Memory & Persistence")
@allure.feature("Memory manager")
@allure.story("summarize_interactions_batch")
@allure.title("duplicate detection is scoped per NPC — another NPC's identical summary is still recorded")
@pytest.mark.asyncio
async def test_summarize_batch_dedup_is_per_npc() -> None:
    """A near-duplicate against NPC A must not block creating the same memory for NPC B."""
    graph = KnowledgeGraph()
    summary = "The merchant trusts the traveller and shares a rumour."
    llm = AsyncMock()
    llm.send_message = AsyncMock(
        return_value=LLMResponse(body=summary, model="stub", usage={}),
    )
    manager = MemoryManager(graph=graph, llm_client=llm)
    npc_a = _MARCUS
    npc_b = make_uuid("npc-livia")
    graph.register_actor_node(npc_a, label="Marcus")
    graph.register_actor_node(npc_b, label="Livia")

    await manager.summarize_interactions_batch(
        [
            (npc_a, "chat a"),
            (npc_b, "chat b"),
        ],
    )

    engine = KnowledgeQueryEngine(graph)
    assert len(engine.get_memories_held_by(npc_a)) == 1
    assert len(engine.get_memories_held_by(npc_b)) == 1


_SUMMARY_TEXT_m = "A heated argument over silver."


_GOOD_NPC = make_uuid("npc-good")


_BAD_NPC = make_uuid("npc-bad")


def _fail_summary_on_bad_pair(messages, **_kwargs) -> LLMResponse:
    """Summariser stub: raise for the pair whose transcript contains BAD."""
    if "BAD" in messages[0].body:
        raise RuntimeError("LLM timeout for one NPC")
    return LLMResponse(body=_SUMMARY_TEXT_m, model="stub", usage={})


def _make_manager_m() -> tuple[MemoryManager, KnowledgeGraph, AsyncMock]:
    graph = KnowledgeGraph()
    llm = AsyncMock()
    return MemoryManager(graph=graph, llm_client=llm), graph, llm


@allure.epic("Memory & Persistence")
@allure.feature("Summary batch resilience")
@allure.story("summarize_interactions_batch")
@allure.title("one NPC's summariser failure does not destroy every other present NPC's summary")
@pytest.mark.asyncio
async def test_summarize_batch_isolates_one_failed_pair(loguru_sink) -> None:
    manager, graph, llm = _make_manager_m()
    graph.register_actor_node(_GOOD_NPC, label="Marcus")
    graph.register_actor_node(_BAD_NPC, label="Cassia")
    llm.send_message = AsyncMock(side_effect=_fail_summary_on_bad_pair)

    await manager.summarize_interactions_batch([(_GOOD_NPC, "GOOD"), (_BAD_NPC, "BAD")])

    memory_nodes = [n for n in graph.all_nodes() if n.source == KnowledgeSource.PERSONAL_EXPERIENCE]
    assert len(memory_nodes) == 1
    assert graph.get_edges_from(_GOOD_NPC)[0][0] == memory_nodes[0].uuid
    assert any(rec["level"].name == "ERROR" for rec in loguru_sink)


@allure.epic("Memory & Persistence")
@allure.feature("Summary batch resilience")
@allure.story("summarize_interactions_batch")
@allure.title("cooperative cancellation propagates instead of being swallowed as a log line")
@pytest.mark.asyncio
async def test_summarize_batch_propagates_cancellation() -> None:
    manager, _graph, llm = _make_manager_m()
    llm.send_message = AsyncMock(side_effect=asyncio.CancelledError())

    with pytest.raises(asyncio.CancelledError):
        await manager.summarize_interactions_batch([(_GOOD_NPC, "x")])


def _valid_player_row() -> dict:
    return {
        "actor_kind": ActorKind.PLAYER.value,
        "actor_uuid": str(make_uuid("player")),
        "actor_name": "Player",
        "action_type": "TALK",
        "description": "I greet the guard.",
        "game_clock": 1.0,
    }


def _legacy_player_row_without_uuid() -> dict:
    """A pre-validator PLAYER row: no ``actor_uuid``. Now illegal."""
    return {
        "actor_kind": ActorKind.PLAYER.value,
        "actor_name": "Player",
        "action_type": "TALK",
        "description": "I greet the guard.",
        "game_clock": 1.0,
    }


@allure.epic("Memory & Persistence")
@allure.feature("Scene action log loader")
@allure.story("G1")
@allure.title("A malformed legacy entry is dropped loudly; valid entries still load")
def test_malformed_entry_is_dropped_not_fatal(loguru_sink) -> None:
    rebuilt = _hydrate_scene_action_log([_legacy_player_row_without_uuid(), _valid_player_row()])

    # Session still loads: the one valid entry survives.
    assert len(rebuilt) == 1
    assert rebuilt[0].actor_kind == ActorKind.PLAYER
    assert rebuilt[0].description == "I greet the guard."

    # And the drop is loud, not silent.
    errors = [rec["message"] for rec in loguru_sink if rec["level"].name == "ERROR"]
    assert any("scene_action_log" in msg for msg in errors)


@allure.epic("Memory & Persistence")
@allure.feature("Scene action log loader")
@allure.story("G1")
@allure.title("An all-valid log round-trips unchanged")
def test_all_valid_entries_load(loguru_sink) -> None:
    rebuilt = _hydrate_scene_action_log([_valid_player_row(), _valid_player_row()])

    assert len(rebuilt) == 2
    assert [rec for rec in loguru_sink if rec["level"].name == "ERROR"] == []


@allure.epic("Memory & Persistence")
@allure.feature("Scene action log loader")
@allure.story("G1")
@allure.title("None / empty JSONB normalises to an empty list")
def test_none_and_empty_normalise() -> None:
    assert _hydrate_scene_action_log(None) == []
    assert _hydrate_scene_action_log([]) == []
