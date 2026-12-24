"""Knowledge query engine and its filter predicates — NPC-accessible knowledge retrieval."""

from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
from types import MappingProxyType
from typing import TYPE_CHECKING
from uuid import UUID

from knowledge.charge import recency_factor
from knowledge.graph import KnowledgeGraph
from knowledge.node import EdgeType, KnowledgeNode, KnowledgeScope, KnowledgeSource

if TYPE_CHECKING:
    from models.character import Character

# Salience dominates: a 0.95 pivotal memory beats a fresh 0.3 routine one at every age.
_SALIENCE_WEIGHT = 0.7
_RECENCY_WEIGHT = 1 - _SALIENCE_WEIGHT

# ``light_without_flame`` vs ``light_without_fire`` scores ~0.86; 0.85 matches it without
# sweeping in concepts that only share a prefix.
_CONCEPT_SIMILARITY = 0.85

_SOURCE_PRIORITY = MappingProxyType(
    {
        KnowledgeSource.PERSONAL_EXPERIENCE: 0,
        KnowledgeSource.FACT: 1,
        KnowledgeSource.HEARSAY: 2,
        KnowledgeSource.RUMOR: 3,
    }
)

_SOURCE_PREFIXES = MappingProxyType(
    {
        KnowledgeSource.RUMOR: "[Rumour] ",
        KnowledgeSource.HEARSAY: "[Heard from someone] ",
        KnowledgeSource.PERSONAL_EXPERIENCE: "[Personal experience] ",
    }
)

_SCOPE_BY_NAME = MappingProxyType({scope.name.lower(): scope for scope in KnowledgeScope})


def _hearsay_recipients(graph: KnowledgeGraph, hearsay_id: UUID) -> set[str]:
    """Return the NPC ids a hearsay node was told to (strings, since edges reloaded from the DB hold strings)."""
    told_by = (
        graph.get_edge_metadata(hearsay_id, target_id)
        for target_id, edge_type in graph.get_edges_from(hearsay_id)
        if edge_type == EdgeType.TOLD_BY
    )
    return {str(metadata["recipient_id"]) for metadata in told_by if "recipient_id" in metadata}


@dataclass
class KnowledgeFilter:
    """Filter criteria for querying the knowledge graph."""

    max_scope: KnowledgeScope = KnowledgeScope.WORLD
    max_education_required: int = 10
    location_id: UUID | None = None
    npc_id: UUID | None = None  # Include personal memories for this NPC


def _node_matches(graph: KnowledgeGraph, node: KnowledgeNode, filt: KnowledgeFilter) -> bool:
    """Return True if ``filt`` lets the node through.

    LOCAL nodes need a matching location, and hearsay with recipients is visible only to them.
    """
    if node.scope > filt.max_scope or node.required_education > filt.max_education_required:
        return False
    if (
        node.scope == KnowledgeScope.LOCAL
        and filt.location_id
        and node.location_id
        and node.location_id != filt.location_id
    ):
        return False
    if node.source == KnowledgeSource.HEARSAY and filt.npc_id is not None:
        recipients = _hearsay_recipients(graph, node.uuid)
        return not recipients or str(filt.npc_id) in recipients
    return True


def _memory_score(memory: KnowledgeNode, now: float) -> float:
    """Convex blend of salience and recency, both in ``[0, 1]``."""
    return _SALIENCE_WEIGHT * memory.salience + _RECENCY_WEIGHT * recency_factor(memory.timestamp, now)


def _rank_by_score(memories: list[KnowledgeNode]) -> list[KnowledgeNode]:
    """Sort by the salience+recency blend, best first.

    "Now" is the freshest timestamp in the pool, since the engine has no game clock.
    """
    now = max((memory.timestamp for memory in memories if memory.timestamp is not None), default=0.0)
    return sorted(memories, key=lambda memory: _memory_score(memory, now), reverse=True)


class KnowledgeQueryEngine:
    """NPC-aware retrieval: each NPC sees only the knowledge its education, location and scope allow."""

    def __init__(self, graph: KnowledgeGraph) -> None:
        self._graph = graph

    def query(self, filt: KnowledgeFilter) -> list[KnowledgeNode]:
        """Return all knowledge nodes matching ``filt``, then the NPC's remaining personal memories."""
        matching = [node for node in self._graph.all_nodes() if _node_matches(self._graph, node, filt)]
        if filt.npc_id:
            matching_ids = {node.uuid for node in matching}
            memories = self._graph.personal_memories_for(filt.npc_id)
            matching.extend(memory for memory in memories if memory.uuid not in matching_ids)
        return matching

    def build_npc_filter(self, npc: Character) -> KnowledgeFilter:
        """Build a KnowledgeFilter from an NPC's education, knowledge scope and location."""
        return KnowledgeFilter(
            max_scope=_SCOPE_BY_NAME.get(npc.knowledge_scope, KnowledgeScope.LOCAL),
            max_education_required=npc.get_attribute("education", 3),
            location_id=npc.location_id,
            npc_id=npc.uuid,
        )

    def get_context_for_npc(self, npc: Character) -> str:
        """Return the knowledge block injected into this NPC's Actor system prompt."""
        nodes = self.query(self.build_npc_filter(npc))
        if not nodes:
            return "You don't have any specific knowledge about this topic."

        nodes.sort(key=lambda node: _SOURCE_PRIORITY[node.source])
        lines = [f"- {_SOURCE_PREFIXES.get(node.source, '')}{node.text}" for node in nodes]
        return "\n".join(lines)

    def get_memories_held_by(self, npc_id: UUID, limit: int | None = 5) -> list[KnowledgeNode]:
        """Return the NPC's PERSONAL_EXPERIENCE memories ranked by salience+recency (``limit=None`` = all)."""
        return _rank_by_score(self._graph.personal_memories_for(npc_id))[:limit]

    def get_memories_about_subject(self, holder_id: UUID, subject_id: UUID) -> list[KnowledgeNode]:
        """Return *holder_id*'s personal memories about *subject_id*, ranked."""
        memories = self._graph.personal_memories_for(holder_id)
        return _rank_by_score([memory for memory in memories if memory.subject_id == subject_id])

    def get_memories_about_concept(self, holder_id: UUID, concept_tag: str) -> list[KnowledgeNode]:
        """Return *holder_id*'s personal memories with a tag similar to *concept_tag*, ranked.

        Concepts have no canonical UUID, hence the fuzzy tag match.
        """
        concept = concept_tag.casefold()
        matched = [
            memory
            for memory in self._graph.personal_memories_for(holder_id)
            if any(SequenceMatcher(a=tag.casefold(), b=concept).ratio() >= _CONCEPT_SIMILARITY for tag in memory.tags)
        ]
        return _rank_by_score(matched)
