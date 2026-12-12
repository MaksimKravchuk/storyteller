"""Preserve a departing NPC's session memories as hearsay for the rest of the city.

Session memories are ``scope=LOCAL``, so once the witness leaves (soft eviction via the NPC ticker
or hard removal via the effect applier) nobody else could learn what happened. Each memory fans out
as one ``HEARSAY`` node per same-city non-witness; the witness keeps its own ``WITNESSED`` edge.

The idempotency tag lives on the ``WITNESSED`` *edge*, not the shared node, so each co-witness
still propagates its own copy when it later leaves.
"""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from knowledge.node import (
    CanonSource,
    KnowledgeNode,
    KnowledgeSource,
)
from knowledge.rumor import fan_out_hearsay, non_witness_city_npcs

if TYPE_CHECKING:
    from knowledge.graph import KnowledgeGraph
    from models.game_state import GameState


_DEPARTURE_PROPAGATION_TAG = "propagated_on_departure"
# Caps the O(memories x recipients) fan-out of one eviction; newest memories go first.
_MAX_MEMORIES_PER_DEPARTURE = 20


def preserve_departing_npc_memories(
    graph: KnowledgeGraph,
    game_state: GameState,
    npc_id: UUID,
    scene_location_id: UUID,
) -> list[UUID]:
    """Fan a departing NPC's session memories out as hearsay; return the new ``HEARSAY`` node ids.

    Idempotent per witness edge. With no reachable recipients the edges are still tagged so later
    evictions do not re-scan them every turn.
    """
    memories = _eligible_memories(graph, npc_id)
    if not memories:
        return []
    recipients = non_witness_city_npcs(game_state, scene_location_id, [npc_id])
    if not recipients:
        for memory in memories:
            _mark_propagated(graph, npc_id, memory.uuid)
        return []
    return _propagate_memories(graph, memories, npc_id, game_state.game_clock, recipients)


def _propagate_memories(
    graph: KnowledgeGraph,
    memories: list[KnowledgeNode],
    told_by: UUID,
    game_time: float,
    recipients: list[tuple[UUID, UUID]],
) -> list[UUID]:
    """Write a hearsay node per (memory, recipient) pair and tag each witness edge."""
    created_ids: list[UUID] = []
    for memory in memories:
        created_ids.extend(fan_out_hearsay(graph, memory.text, told_by, game_time, recipients))
        _mark_propagated(graph, told_by, memory.uuid)
    return created_ids


def _eligible_memories(graph: KnowledgeGraph, npc_id: UUID) -> list[KnowledgeNode]:
    """Return the departing NPC's propagatable session memories, newest first, capped."""
    candidates = [node for node in graph.personal_memories_for(npc_id) if _is_propagatable(graph, node, npc_id)]
    candidates.sort(
        key=lambda memory: float("-inf") if memory.timestamp is None else memory.timestamp,
        reverse=True,
    )
    return candidates[:_MAX_MEMORIES_PER_DEPARTURE]


def _is_propagatable(graph: KnowledgeGraph, node: KnowledgeNode, witness_id: UUID) -> bool:
    """Return True if ``witness_id``'s witnessing of ``node`` should propagate on departure."""
    if node.canon != CanonSource.SESSION:
        return False
    if node.source != KnowledgeSource.PERSONAL_EXPERIENCE:
        return False
    if not (node.text or "").strip():
        return False
    return not graph.edge_has_flag(witness_id, node.uuid, _DEPARTURE_PROPAGATION_TAG)


def _mark_propagated(graph: KnowledgeGraph, witness_id: UUID, memory_id: UUID) -> None:
    """Tag the ``witness_id → memory_id`` edge so that witness's re-departure is a no-op."""
    graph.flag_edge(witness_id, memory_id, _DEPARTURE_PROPAGATION_TAG)
