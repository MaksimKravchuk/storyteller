"""KnowledgeNode ↔ DB row converters."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any
from uuid import UUID

from pydantic_core import to_jsonable_python

from db.converters._common import entity_kwargs, entity_row
from knowledge.node import EdgeType, KnowledgeNode, KnowledgeScope

_FIELDS = ("required_education", "tags", "timestamp")
# Columns added after launch: a row without one falls back to the KnowledgeNode default.
_NEWER_FIELDS = ("salience", "valence", "charge_intensity", "charge_category", "subject", "object", "action", "outcome")
_NEWER_COLUMNS = (*_NEWER_FIELDS, "subject_id", "canon")


def knowledge_node_to_row(node: KnowledgeNode, game_state_id: str) -> dict[str, Any]:
    return {
        **entity_row(node, game_state_id, (*_FIELDS, *_NEWER_FIELDS), ("location_id", "subject_id")),
        "content": node.text,
        "scope": node.scope.name.lower(),
        "source": node.source.value,
        "canon": node.canon.value,
    }


def row_to_knowledge_node(row: Mapping[str, Any]) -> KnowledgeNode:
    newer = {name: row[name] for name in _NEWER_COLUMNS if name in row}
    return KnowledgeNode(
        text=row["content"],
        scope=KnowledgeScope[row["scope"].upper()],
        source=row["source"],
        **entity_kwargs(row, (*_FIELDS, "location_id")),
        **newer,
    )


def knowledge_edge_to_row(
    game_state_id: str,
    from_node_id: UUID,
    to_node_id: UUID,
    edge_type: EdgeType,
    metadata: dict[str, Any],
) -> dict[str, Any]:
    """Convert one in-memory graph edge to a DB row."""
    return {
        "game_state_id": game_state_id,
        "from_node_id": from_node_id,
        "to_node_id": to_node_id,
        "edge_type": edge_type.value,
        "metadata_": to_jsonable_python(metadata),  # UUID → str, Enum → value
    }
