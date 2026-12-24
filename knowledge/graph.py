"""Knowledge graph — networkx-backed storage for all world knowledge and NPC memories."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any
from uuid import UUID

import networkx as nx

from knowledge.node import EdgeType, KnowledgeNode, KnowledgeSource

_NODE_DATA_KEY = "data"
_EDGE_TYPE_KEY = "edge_type"
GraphEdge = tuple[UUID, UUID, EdgeType, dict[str, Any]]


class KnowledgeGraph:
    """Directed graph of ``KnowledgeNode``s with typed, metadata-carrying edges.

    ``_witness_memory_index`` maps witness NPC -> ``PERSONAL_EXPERIENCE`` node ids it has a
    ``WITNESSED`` edge to, so per-NPC memory lookups on every Actor turn avoid a full graph walk.
    """

    def __init__(self) -> None:
        self.digraph: nx.DiGraph[UUID] = nx.DiGraph()
        self._witness_memory_index: dict[UUID, set[UUID]] = {}

    # ------------------------------------------------------------------
    # Node operations
    # ------------------------------------------------------------------

    def add_node(self, node: KnowledgeNode) -> UUID:
        """Add a knowledge node. Returns its UUID."""
        self.digraph.add_node(node.uuid, data=node)
        return node.uuid

    def register_actor_node(self, actor_id: UUID, label: str = "") -> None:
        """Register an NPC/actor as an endpoint for ``WITNESSED`` edges.

        The node has no ``data`` payload, so it stays invisible to ``all_nodes()`` and queries.
        """
        self.digraph.add_node(actor_id, label=label)

    def get_node(self, node_id: UUID) -> KnowledgeNode | None:
        if node_id in self.digraph:
            return self.digraph.nodes[node_id].get(_NODE_DATA_KEY)
        return None

    def remove_node(self, node_id: UUID) -> None:
        if node_id not in self.digraph:
            return
        self._evict_from_witness_index(node_id)
        self.digraph.remove_node(node_id)

    # ------------------------------------------------------------------
    # Edge operations
    # ------------------------------------------------------------------

    def add_edge(
        self,
        from_id: UUID,
        to_id: UUID,
        edge_type: EdgeType,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        """Add a directed edge.

        For ``WITNESSED`` edges, ``add_node`` the target first or the witness index silently misses it.
        """
        edge_attrs = _edge_metadata(metadata or {})
        edge_attrs[_EDGE_TYPE_KEY] = edge_type
        self.digraph.add_edge(from_id, to_id, **edge_attrs)
        self._maybe_index_witness_edge(from_id, to_id, edge_type)

    # ------------------------------------------------------------------
    # Queries
    # ------------------------------------------------------------------

    def all_nodes(self) -> list[KnowledgeNode]:
        """Return every node in the graph."""
        return [
            self.digraph.nodes[nid][_NODE_DATA_KEY]
            for nid in self.digraph.nodes
            if _NODE_DATA_KEY in self.digraph.nodes[nid]
        ]

    def get_edges_from(self, node_id: UUID) -> list[tuple[UUID, EdgeType]]:
        """Return (target_id, edge_type) for all outgoing edges."""
        if node_id not in self.digraph:
            return []
        return [
            (target, _edge_type_from_attrs(edge_attrs))
            for _, target, edge_attrs in self.digraph.out_edges(node_id, data=True)
        ]

    def get_edge_metadata(self, from_id: UUID, to_id: UUID) -> dict[str, Any]:
        """Return metadata for ``from_id → to_id``, excluding the stored edge type."""
        if from_id not in self.digraph or to_id not in self.digraph[from_id]:
            return {}
        return _edge_metadata(self.digraph[from_id][to_id])

    def all_edges(self) -> list[GraphEdge]:
        """Return every graph edge, including data-less actor root edges."""
        return [
            (source_id, target_id, _edge_type_from_attrs(edge_attrs), _edge_metadata(edge_attrs))
            for source_id, target_id, edge_attrs in self.digraph.out_edges(data=True)
        ]

    def edge_has_flag(self, from_id: UUID, to_id: UUID, flag: str) -> bool:
        """Return whether the ``from_id → to_id`` edge carries a truthy ``flag``.

        Per-edge flags carry per-witness state on nodes shared by many co-witnesses.
        """
        if from_id not in self.digraph or to_id not in self.digraph[from_id]:
            return False
        return bool(self.digraph[from_id][to_id].get(flag))

    def flag_edge(self, from_id: UUID, to_id: UUID, flag: str) -> None:
        """Mark the ``from_id → to_id`` edge with a boolean ``flag``; no-op when the edge is missing."""
        if from_id in self.digraph and to_id in self.digraph[from_id]:
            self.digraph[from_id][to_id][flag] = True

    def personal_memories_for(self, npc_id: UUID) -> list[KnowledgeNode]:
        """Return every ``PERSONAL_EXPERIENCE`` node witnessed by *npc_id* (index-backed)."""
        memory_ids = self._witness_memory_index.get(npc_id)
        if not memory_ids:
            return []
        memories: list[KnowledgeNode] = []
        for memory_id in memory_ids:
            node = self.get_node(memory_id)
            if node is not None:
                memories.append(node)
        return memories

    def resolve_subject_identity(
        self,
        holder_id: UUID,
        subject_id: UUID,
        predicate: Callable[[KnowledgeNode], bool],
    ) -> int:
        """Backfill ``subject_id`` on *holder_id*'s anonymous memories matching *predicate*.

        Already-resolved memories are never overwritten. Returns the number of nodes updated.
        """
        updated = 0
        for memory in self.personal_memories_for(holder_id):
            if memory.subject_id is not None:
                continue
            if not predicate(memory):
                continue
            memory.subject_id = subject_id
            updated += 1
        return updated

    # ------------------------------------------------------------------
    # Internal index maintenance
    # ------------------------------------------------------------------

    def _maybe_index_witness_edge(self, from_id: UUID, to_id: UUID, edge_type: EdgeType) -> None:
        if edge_type != EdgeType.WITNESSED:
            return
        target = self.get_node(to_id)
        if target is None or target.source != KnowledgeSource.PERSONAL_EXPERIENCE:
            return
        self._witness_memory_index.setdefault(from_id, set()).add(to_id)

    def _evict_from_witness_index(self, node_id: UUID) -> None:
        """Drop *node_id* from the index as both a witness key and a memory value."""
        self._witness_memory_index.pop(node_id, None)
        empty_witnesses: list[UUID] = []
        for witness_id, memory_ids in self._witness_memory_index.items():
            memory_ids.discard(node_id)
            if not memory_ids:
                empty_witnesses.append(witness_id)
        for witness_id in empty_witnesses:
            self._witness_memory_index.pop(witness_id, None)


def _edge_type_from_attrs(edge_attrs: dict[str, Any]) -> EdgeType:
    raw_type = edge_attrs.get(_EDGE_TYPE_KEY, EdgeType.WITNESSED)
    if isinstance(raw_type, EdgeType):
        return raw_type
    return EdgeType(raw_type)


def _edge_metadata(edge_attrs: dict[str, Any]) -> dict[str, Any]:
    return {key: attr_value for key, attr_value in edge_attrs.items() if key != _EDGE_TYPE_KEY}
