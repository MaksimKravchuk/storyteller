"""Tests for knowledge.memory — MemoryManager.summarize_interaction / create_memory_from_event."""

from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock
from uuid import UUID

import allure
import pytest

from db.repo_loader import _hydrate_scene_action_log
from knowledge import graph as graph_mod
from knowledge import memory as memory_mod
from knowledge import node as node_mod
from knowledge import query as query_mod
from llm.message import LLMResponse
from models import game_state as game_state_mod
from models import scene_action_log as action_log_mod
from tests._memory_helpers import make_memory_manager
from tests._uuid_helpers import make_uuid

pytestmark = [allure.epic("Memory & Persistence")]

KnowledgeGraph = graph_mod.KnowledgeGraph
PlayerState = game_state_mod.PlayerState
ActorKind = action_log_mod.ActorKind
MemoryEvent = memory_mod.MemoryEvent
MemoryEventResult = memory_mod.MemoryEventResult
record_player_learned_fact = memory_mod.record_player_learned_fact
CanonSource = node_mod.CanonSource
EdgeType = node_mod.EdgeType
KnowledgeNode = node_mod.KnowledgeNode
KnowledgeScope = node_mod.KnowledgeScope
KnowledgeSource = node_mod.KnowledgeSource
KnowledgeQueryEngine = query_mod.KnowledgeQueryEngine

_SUMMARY_TEXT = "The merchant now trusts the traveller and shared a rumour."
_LOCATION_ID = make_uuid("loc-agora")
_UNKNOWN_NPC = make_uuid("unknown-npc-uuid")
_MARCUS = make_uuid("npc-marcus")


def _seed_npc_node(graph: KnowledgeGraph) -> UUID:
    npc_node = KnowledgeNode(
        text="Marcus the legionary",
        scope=KnowledgeScope.LOCAL,
        source=KnowledgeSource.FACT,
    )
    return graph.add_node(npc_node)


@allure.feature("Memory manager")
@allure.story("summarize_interactions_batch")
@allure.title("summarize_interactions_batch creates a memory node and links it to an existing NPC with WITNESSED")
@pytest.mark.asyncio
async def test_summarize_batch_links_to_existing_npc() -> None:
    """When the NPC is already in the graph, a WITNESSED edge is added from NPC to the memory."""
    manager, graph, llm = make_memory_manager(_SUMMARY_TEXT)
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


@allure.feature("Memory manager")
@allure.story("summarize_interactions_batch")
@allure.title("summarize_interactions_batch still creates a node when the npc_id is missing from the graph")
@pytest.mark.asyncio
async def test_summarize_batch_no_edge_when_npc_missing() -> None:
    """With an unknown npc_id, the node is added but no edge is created."""
    manager, graph, _ = make_memory_manager(_SUMMARY_TEXT)
    await manager.summarize_interactions_batch([(_UNKNOWN_NPC, "whatever")])
    nodes = graph.all_nodes()
    assert len(nodes) == 1
    assert graph.get_edges_from(_UNKNOWN_NPC) == []


@allure.feature("Memory manager")
@allure.story("summarize_interactions_batch")
@allure.title("summarize_interactions_batch tags every produced memory node with the supplied location_id")
@pytest.mark.asyncio
async def test_summarize_batch_propagates_location_id() -> None:
    """Dialogue summary memories must carry location_id like memories from create_memory_from_event."""
    manager, graph, _ = make_memory_manager(_SUMMARY_TEXT)
    npc_id = _seed_npc_node(graph)

    await manager.summarize_interactions_batch(
        [(npc_id, "Player: greetings\nMarcus: hail")],
        location_id=_LOCATION_ID,
    )

    memory_nodes = [n for n in graph.all_nodes() if n.source == KnowledgeSource.PERSONAL_EXPERIENCE]
    assert len(memory_nodes) == 1
    assert memory_nodes[0].location_id == _LOCATION_ID


@allure.feature("Memory manager")
@allure.story("summarize_interactions_batch")
@allure.title("summarize_interactions_batch stamps the supplied salience on the produced memory node")
@pytest.mark.asyncio
async def test_summarize_batch_stamps_salience() -> None:
    """Retaliation/dialogue paths each pick a different preset; the manager honours it verbatim."""
    manager, graph, _ = make_memory_manager(_SUMMARY_TEXT)
    npc_id = _seed_npc_node(graph)

    await manager.summarize_interactions_batch(
        [(npc_id, "[retaliation] Player: stop\nMarcus: never")],
        salience=0.85,
    )

    memory_nodes = [n for n in graph.all_nodes() if n.source == KnowledgeSource.PERSONAL_EXPERIENCE]
    assert len(memory_nodes) == 1
    assert memory_nodes[0].salience == pytest.approx(0.85)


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


@allure.feature("Memory manager")
@allure.story("record_player_learned_fact")
@allure.title("record_player_learned_fact is a no-op when canonical_id is None")
def test_record_player_learned_fact_noop_on_none() -> None:
    """``canonical_id=None`` must not pollute ``learned_facts``."""
    player = PlayerState(name="Player")
    record_player_learned_fact(player, None)
    assert player.learned_facts == set()


_TRUST_SUMMARY = "The merchant trusts the traveller and shares a rumour."
# (title, first summary, second summary, summaries kept). The high-overlap pair pins the Jaccard
# cutoff: 8/14≈0.57 overlap must stay below the 0.65 threshold — without it, dropping
# ``_DEDUP_JACCARD_THRESHOLD`` toward 0.5 would silently start collapsing distinct topics.
_DEDUP_CASES = (
    (
        "near-duplicate dialogue summary for the same NPC is skipped on write",
        _TRUST_SUMMARY,
        "The merchant now trusts the traveller and shared a rumour.",
        1,
    ),
    (
        "dissimilar dialogue summaries for the same NPC are kept as distinct memories",
        _TRUST_SUMMARY,
        "Marcus dislikes the player after the brawl in the tavern.",
        2,
    ),
    (
        "summaries with high token overlap but below the dedup threshold are kept distinct",
        "alpha beta gamma delta epsilon zeta eta theta iota kappa lambda",
        "alpha beta gamma delta epsilon zeta eta theta mu nu xi",
        2,
    ),
)


@allure.feature("Memory manager")
@allure.story("summarize_interactions_batch")
@allure.title("{title}")
@pytest.mark.parametrize(("title", "first", "second", "kept"), _DEDUP_CASES, ids=["near-dup", "dissimilar", "overlap"])
@pytest.mark.asyncio
async def test_summarize_batch_dedup_threshold(title: str, first: str, second: str, kept: int) -> None:
    manager, graph, llm = make_memory_manager()
    llm.send_message = AsyncMock(
        side_effect=[LLMResponse(body=body, model="stub", usage={}) for body in (first, second)],
    )
    graph.register_actor_node(_MARCUS, label="Marcus")

    await manager.summarize_interactions_batch([(_MARCUS, "chat one")])
    await manager.summarize_interactions_batch([(_MARCUS, "chat two")])

    memories = KnowledgeQueryEngine(graph).get_memories_held_by(_MARCUS)
    assert sorted(memory.text for memory in memories) == sorted([first, second][:kept])


@allure.feature("Memory manager")
@allure.story("summarize_interactions_batch")
@allure.title("duplicate detection is scoped per NPC — another NPC's identical summary is still recorded")
@pytest.mark.asyncio
async def test_summarize_batch_dedup_is_per_npc() -> None:
    """A near-duplicate against NPC A must not block creating the same memory for NPC B."""
    manager, graph, _ = make_memory_manager(_TRUST_SUMMARY)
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


@allure.feature("Summary batch resilience")
@allure.story("summarize_interactions_batch")
@allure.title("one NPC's summariser failure does not destroy every other present NPC's summary")
@pytest.mark.asyncio
async def test_summarize_batch_isolates_one_failed_pair(loguru_sink) -> None:
    manager, graph, llm = make_memory_manager()
    graph.register_actor_node(_GOOD_NPC, label="Marcus")
    graph.register_actor_node(_BAD_NPC, label="Cassia")
    llm.send_message = AsyncMock(side_effect=_fail_summary_on_bad_pair)

    await manager.summarize_interactions_batch([(_GOOD_NPC, "GOOD"), (_BAD_NPC, "BAD")])

    memory_nodes = [n for n in graph.all_nodes() if n.source == KnowledgeSource.PERSONAL_EXPERIENCE]
    assert len(memory_nodes) == 1
    assert graph.get_edges_from(_GOOD_NPC)[0][0] == memory_nodes[0].uuid
    assert any(rec["level"].name == "ERROR" for rec in loguru_sink)


@allure.feature("Summary batch resilience")
@allure.story("summarize_interactions_batch")
@allure.title("cooperative cancellation propagates instead of being swallowed as a log line")
@pytest.mark.asyncio
async def test_summarize_batch_propagates_cancellation() -> None:
    manager, _graph, llm = make_memory_manager()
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
    legacy_row = _valid_player_row()
    legacy_row.pop("actor_uuid")
    return legacy_row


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


@allure.feature("Scene action log loader")
@allure.story("G1")
@allure.title("An all-valid log round-trips unchanged")
def test_all_valid_entries_load(loguru_sink) -> None:
    rebuilt = _hydrate_scene_action_log([_valid_player_row(), _valid_player_row()])

    assert len(rebuilt) == 2
    assert [rec for rec in loguru_sink if rec["level"].name == "ERROR"] == []


@allure.feature("Scene action log loader")
@allure.story("G1")
@allure.title("None / empty JSONB normalises to an empty list")
def test_none_and_empty_normalise() -> None:
    assert _hydrate_scene_action_log(None) == []
    assert _hydrate_scene_action_log([]) == []
