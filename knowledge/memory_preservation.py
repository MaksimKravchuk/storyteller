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

from knowledge.node import CanonSource, KnowledgeNode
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
    created_ids: list[UUID] = []
    for memory in memories:
        created_ids.extend(fan_out_hearsay(graph, memory.text, npc_id, game_state.game_clock, recipients))
        graph.flag_edge(npc_id, memory.uuid, _DEPARTURE_PROPAGATION_TAG)
    return created_ids


def _eligible_memories(graph: KnowledgeGraph, npc_id: UUID) -> list[KnowledgeNode]:
    """Return the departing NPC's propagatable session memories, newest first, capped."""
    candidates = [
        memory
        for memory in graph.personal_memories_for(npc_id)
        if memory.canon == CanonSource.SESSION
        and memory.text.strip()
        and not graph.edge_has_flag(npc_id, memory.uuid, _DEPARTURE_PROPAGATION_TAG)
    ]
    candidates.sort(
        key=lambda memory: float("-inf") if memory.timestamp is None else memory.timestamp,
        reverse=True,
    )
    return candidates[:_MAX_MEMORIES_PER_DEPARTURE]
