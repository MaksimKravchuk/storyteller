"""Knowledge graph — networkx-backed storage for all world knowledge and NPC memories."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import networkx as nx

from knowledge.node import EdgeType, KnowledgeNode, KnowledgeSource

GraphEdge = tuple[UUID, UUID, EdgeType, dict[str, Any]]


class KnowledgeGraph:
    """Directed graph of ``KnowledgeNode``s with typed, metadata-carrying edges.

    ``_witness_memory_index`` maps witness NPC -> ``PERSONAL_EXPERIENCE`` node ids it has a
    ``WITNESSED`` edge to, so per-NPC memory lookups on every Actor turn avoid a full graph walk.
    """

    def __init__(self) -> None:
        self.digraph: nx.DiGraph[UUID] = nx.DiGraph()
        self._witness_memory_index: dict[UUID, set[UUID]] = {}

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
        return self.digraph.nodes[node_id].get("data") if node_id in self.digraph else None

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
        self.digraph.add_edge(from_id, to_id, **{**(metadata or {}), "edge_type": edge_type})
        if edge_type == EdgeType.WITNESSED:
            target = self.get_node(to_id)
            if target is not None and target.source == KnowledgeSource.PERSONAL_EXPERIENCE:
                self._witness_memory_index.setdefault(from_id, set()).add(to_id)

    def all_nodes(self) -> list[KnowledgeNode]:
        """Return every knowledge node (actor nodes carry no ``data`` and are skipped)."""
        return [attrs["data"] for _, attrs in self.digraph.nodes(data=True) if "data" in attrs]

    def get_edges_from(self, node_id: UUID) -> list[tuple[UUID, EdgeType]]:
        """Return (target_id, edge_type) for all outgoing edges."""
        if node_id not in self.digraph:
            return []
        return [(target, attrs["edge_type"]) for _, target, attrs in self.digraph.out_edges(node_id, data=True)]

    def get_edge_metadata(self, from_id: UUID, to_id: UUID) -> dict[str, Any]:
        """Return metadata for ``from_id → to_id``, excluding the stored edge type."""
        return _edge_metadata(self.digraph.get_edge_data(from_id, to_id, default={}))

    def all_edges(self) -> list[GraphEdge]:
        """Return every graph edge, including data-less actor root edges."""
        return [
            (source, target, attrs["edge_type"], _edge_metadata(attrs))
            for source, target, attrs in self.digraph.out_edges(data=True)
        ]

    def edge_has_flag(self, from_id: UUID, to_id: UUID, flag: str) -> bool:
        """Return whether the ``from_id → to_id`` edge carries a truthy ``flag``.

        Per-edge flags carry per-witness state on nodes shared by many co-witnesses.
        """
        return bool(self.digraph.get_edge_data(from_id, to_id, default={}).get(flag))

    def flag_edge(self, from_id: UUID, to_id: UUID, flag: str) -> None:
        """Mark the ``from_id → to_id`` edge with a boolean ``flag``; no-op when the edge is missing."""
        if self.digraph.has_edge(from_id, to_id):
            self.digraph.edges[from_id, to_id][flag] = True

    def personal_memories_for(self, npc_id: UUID) -> list[KnowledgeNode]:
        """Return every ``PERSONAL_EXPERIENCE`` node witnessed by *npc_id* (index-backed)."""
        return [self.digraph.nodes[memory_id]["data"] for memory_id in self._witness_memory_index.get(npc_id, ())]


def _edge_metadata(edge_attrs: dict[str, Any]) -> dict[str, Any]:
    return {key: attr_value for key, attr_value in edge_attrs.items() if key != "edge_type"}
