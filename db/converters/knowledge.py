"""KnowledgeNode ↔ DB row converters."""

from __future__ import annotations

from enum import Enum
from typing import Any
from uuid import UUID

from db.converters._common import entity_kwargs, entity_row
from knowledge.node import EdgeType, KnowledgeNode, KnowledgeScope

_EDGE_TYPE = "edge_type"
_SUBJECT_ID = "subject_id"
_FIELDS = ("required_education", "tags", "timestamp")
# Columns added after launch: a row without one falls back to the KnowledgeNode default.
_NEWER_FIELDS = ("salience", "valence", "charge_intensity", "charge_category", "subject", "object", "action", "outcome")
_NEWER_COLUMNS = (*_NEWER_FIELDS, _SUBJECT_ID, "canon")


def knowledge_node_to_row(node: KnowledgeNode, game_state_id: str) -> dict[str, Any]:
    return {
        **entity_row(node, game_state_id, (*_FIELDS, *_NEWER_FIELDS), ("location_id", _SUBJECT_ID)),
        "content": node.text,
        "scope": node.scope.name.lower(),
        "source": node.source.value,
        "canon": node.canon.value,
    }


def row_to_knowledge_node(row) -> KnowledgeNode:
    newer = {name: row[name] for name in _NEWER_COLUMNS if name in row}
    return KnowledgeNode(
        text=row["content"],
        scope=KnowledgeScope[row["scope"].upper()],
        source=row["source"],
        **entity_kwargs(row, _FIELDS, ("location_id",)),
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
        _EDGE_TYPE: edge_type.value,
        "metadata_": edge_metadata_to_json(metadata),
    }


def edge_metadata_to_json(metadata: dict[str, Any]) -> dict[str, Any]:
    """Return edge metadata in a JSONB-safe shape, excluding ``edge_type``."""
    converted = {meta_key: _json_safe(meta_value) for meta_key, meta_value in metadata.items()}
    converted.pop(_EDGE_TYPE, None)
    return converted


def _json_safe(raw_value: Any) -> Any:
    if isinstance(raw_value, UUID):
        return str(raw_value)
    if isinstance(raw_value, Enum):
        return raw_value.value
    if isinstance(raw_value, list | tuple):
        return [_json_safe(meta_entry) for meta_entry in raw_value]
    if isinstance(raw_value, dict):
        return {str(meta_key): _json_safe(meta_value) for meta_key, meta_value in raw_value.items()}
    return raw_value
