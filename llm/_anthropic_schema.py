"""Harden Pydantic JSON schemas for the Anthropic structured-output beta (returns a fresh copy)."""

from __future__ import annotations

from typing import Any

_KEY_TYPE = "type"

# Rejected by the beta on ``integer`` nodes.
_INTEGER_RANGE_KEYS = frozenset(("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"))

# Rejected by the beta on ``array`` nodes (Pydantic emits ``maxItems`` for ``Field(max_length=...)``).
_ARRAY_LENGTH_KEYS = frozenset(("minItems", "maxItems", "uniqueItems"))

# Validation-neutral metadata that inflates the beta's schema-complexity score.
_NOISE_KEYS = frozenset(("title", "description", "default", "examples"))

# Maps of user-defined names: ``_NOISE_KEYS`` must not strip a field literally named ``description``.
_PROPERTY_MAP_KEYS = frozenset(("properties", "$defs", "definitions", "patternProperties"))


def harden_anthropic_schema(node: Any) -> Any:
    """Return a normalised copy of ``node`` ready for the beta endpoint."""
    if isinstance(node, dict):
        return _harden_dict(node)
    if isinstance(node, list):
        return [harden_anthropic_schema(child) for child in node]
    return node


def _harden_dict(node: dict[str, Any]) -> dict[str, Any]:
    """Apply node-level constraints after recursing into the dict's children."""
    walked: dict[str, Any] = {}
    for key, raw_value in node.items():
        if key in _NOISE_KEYS:
            continue
        walked[key] = _walk_value(key, raw_value)
    return _stamp_constraints(walked)


def _walk_value(key: str, raw_value: Any) -> Any:
    """Pick the right walker for ``raw_value`` based on its parent ``key``."""
    if key in _PROPERTY_MAP_KEYS and isinstance(raw_value, dict):
        return {prop_name: harden_anthropic_schema(prop_schema) for prop_name, prop_schema in raw_value.items()}
    return harden_anthropic_schema(raw_value)


def _stamp_constraints(node: dict[str, Any]) -> dict[str, Any]:
    """Stamp ``additionalProperties: false`` and strip type-specific unsupported keys."""
    node_type = node.get(_KEY_TYPE)
    if node_type == "object" and "additionalProperties" not in node:
        node["additionalProperties"] = False
    if node_type == "integer":
        for unsupported_integer_key in _INTEGER_RANGE_KEYS:
            node.pop(unsupported_integer_key, None)
    if node_type == "array":
        for unsupported_array_key in _ARRAY_LENGTH_KEYS:
            node.pop(unsupported_array_key, None)
    return node
