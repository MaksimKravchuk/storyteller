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

# ``light_without_flame`` vs ``light_without_fire`` scores ~0.86; 0.85 matches it without
# sweeping in concepts that only share a prefix.
_CONCEPT_FUZZY_DEFAULT = 0.85

if TYPE_CHECKING:
    from models.character import Character

_DEFAULT_SORT_PRIORITY = 99

# Salience dominates: a 0.95 pivotal memory beats a fresh 0.3 routine one at every age.
_SALIENCE_WEIGHT = 0.7
_RECENCY_WEIGHT = 1 - _SALIENCE_WEIGHT
_FLOAT_ZERO = float(0)

_RECIPIENT_ID_KEY = "recipient_id"
_MISSING_RECIPIENT = object()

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


def passes_location(
    node: KnowledgeNode,
    location_id: UUID | None,
) -> bool:
    """Local-scope nodes are only visible when their location matches."""
    if not location_id or not node.location_id:
        return True
    if node.scope == KnowledgeScope.LOCAL:
        return node.location_id == location_id
    return True


def passes_hearsay_ownership(
    graph: KnowledgeGraph,
    node: KnowledgeNode,
    npc_id: UUID | None,
) -> bool:
    """Return whether a HEARSAY node is visible to ``npc_id`` under ownership metadata."""
    if node.source != KnowledgeSource.HEARSAY or npc_id is None:
        return True
    owned_recipients = _hearsay_recipient_ids(graph, node.uuid)
    if not owned_recipients:
        return True
    return any(str(recipient_id) == str(npc_id) for recipient_id in owned_recipients)


def _hearsay_recipient_ids(graph: KnowledgeGraph, hearsay_id: UUID) -> list[object]:
    recipient_ids: list[object] = []
    for target_id, edge_type in graph.get_edges_from(hearsay_id):
        if edge_type != EdgeType.TOLD_BY:
            continue
        metadata = graph.get_edge_metadata(hearsay_id, target_id)
        recipient_id = metadata.get(_RECIPIENT_ID_KEY, _MISSING_RECIPIENT)
        if recipient_id is not _MISSING_RECIPIENT:
            recipient_ids.append(recipient_id)
    return recipient_ids


def concept_tag_matches(tags: list[str], target: str, threshold: float) -> bool:
    """Return True if any of *tags* is case-insensitively similar enough to *target*."""
    folded_target = target.casefold()
    for tag in tags:
        if SequenceMatcher(a=tag.casefold(), b=folded_target).ratio() >= threshold:
            return True
    return False


def append_personal_memories(
    graph: KnowledgeGraph,
    npc_id: UUID,
    matching_nodes: list[KnowledgeNode],
) -> None:
    """Append *npc_id*'s personal-experience nodes that aren't already in the result list."""
    existing_ids = {node.uuid for node in matching_nodes}
    for memory in graph.personal_memories_for(npc_id):
        if memory.uuid not in existing_ids:
            matching_nodes.append(memory)


@dataclass
class KnowledgeFilter:
    """Filter criteria for querying the knowledge graph."""

    max_scope: KnowledgeScope = KnowledgeScope.WORLD
    max_education_required: int = 10
    location_id: UUID | None = None
    npc_id: UUID | None = None  # Include personal memories for this NPC


def _node_matches(graph: KnowledgeGraph, node: KnowledgeNode, filt: KnowledgeFilter) -> bool:
    """Return True if a node passes all filter criteria."""
    return (
        node.scope <= filt.max_scope
        and node.required_education <= filt.max_education_required
        and passes_location(node, filt.location_id)
        and passes_hearsay_ownership(graph, node, filt.npc_id)
    )


def _now_reference(memories: list[KnowledgeNode]) -> float:
    """Use the freshest timestamp in the pool as "now" (the engine has no game clock)."""
    timestamps = [memory.timestamp for memory in memories if memory.timestamp is not None]
    if not timestamps:
        return _FLOAT_ZERO
    return max(timestamps)


def _memory_score(memory: KnowledgeNode, now: float) -> float:
    """Convex blend of salience and recency, both in ``[0, 1]``."""
    recency = recency_factor(memory.timestamp, now)
    return _SALIENCE_WEIGHT * memory.salience + _RECENCY_WEIGHT * recency


def _rank_by_score(memories: list[KnowledgeNode]) -> list[KnowledgeNode]:
    """Sort *memories* in place by the salience+recency blend, newest-impactful first."""
    now = _now_reference(memories)
    memories.sort(key=lambda memory: _memory_score(memory, now), reverse=True)
    return memories


class KnowledgeQueryEngine:
    """NPC-aware retrieval: each NPC sees only the knowledge its education, location and scope allow."""

    def __init__(self, graph: KnowledgeGraph) -> None:
        self._graph = graph

    def query(self, filt: KnowledgeFilter) -> list[KnowledgeNode]:
        """Return all knowledge nodes matching ``filt``."""
        graph = self._graph
        matching_nodes = [node for node in graph.all_nodes() if _node_matches(graph, node, filt)]
        if filt.npc_id:
            append_personal_memories(self._graph, filt.npc_id, matching_nodes)

        return matching_nodes

    def build_npc_filter(self, npc: Character) -> KnowledgeFilter:
        """Build a KnowledgeFilter from an NPC's education, knowledge scope and location."""
        scope_map = {
            "local": KnowledgeScope.LOCAL,
            "city": KnowledgeScope.CITY,
            "region": KnowledgeScope.REGION,
            "country": KnowledgeScope.COUNTRY,
            "world": KnowledgeScope.WORLD,
        }
        return KnowledgeFilter(
            max_scope=scope_map.get(npc.knowledge_scope, KnowledgeScope.LOCAL),
            max_education_required=npc.get_attribute("education", 3),
            location_id=npc.location_id,
            npc_id=npc.uuid,
        )

    def get_context_for_npc(self, npc: Character) -> str:
        """Return the knowledge block injected into this NPC's Actor system prompt."""
        npc_filter = self.build_npc_filter(npc)
        nodes = self.query(npc_filter)
        if not nodes:
            return "You don't have any specific knowledge about this topic."

        nodes.sort(key=lambda node: _SOURCE_PRIORITY.get(node.source, _DEFAULT_SORT_PRIORITY))
        lines = [f"- {_SOURCE_PREFIXES.get(node.source, '')}{node.text}" for node in nodes]
        return "\n".join(lines)

    def get_memories_held_by(self, npc_id: UUID, limit: int | None = 5) -> list[KnowledgeNode]:
        """Return the NPC's PERSONAL_EXPERIENCE memories ranked by salience+recency (``limit=None`` = all)."""
        return _rank_by_score(self._graph.personal_memories_for(npc_id))[:limit]

    def get_memories_about_subject(
        self,
        holder_id: UUID,
        subject_id: UUID,
        limit: int | None = None,
    ) -> list[KnowledgeNode]:
        """Return *holder_id*'s ranked personal memories about *subject_id* (``limit=None`` = all)."""
        matched = [memory for memory in self._graph.personal_memories_for(holder_id) if memory.subject_id == subject_id]
        return _rank_by_score(matched)[:limit]

    def get_memories_about_concept(
        self,
        holder_id: UUID,
        concept_tag: str,
        fuzzy_threshold: float = _CONCEPT_FUZZY_DEFAULT,
        limit: int | None = None,
    ) -> list[KnowledgeNode]:
        """Return *holder_id*'s ranked personal memories with a tag fuzzily matching *concept_tag*.

        Concepts have no canonical UUID, so this is the tag-keyed counterpart to
        :meth:`get_memories_about_subject`.
        """
        matched = [
            memory
            for memory in self._graph.personal_memories_for(holder_id)
            if concept_tag_matches(memory.tags, concept_tag, fuzzy_threshold)
        ]
        return _rank_by_score(matched)[:limit]
