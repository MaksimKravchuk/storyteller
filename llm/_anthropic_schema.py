"""Harden Pydantic JSON schemas for the Anthropic structured-output beta."""

from __future__ import annotations

from typing import Any

from pydantic import JsonValue

# Rejected by the beta on ``integer`` nodes.
_INTEGER_RANGE_KEYS = frozenset(("minimum", "maximum", "exclusiveMinimum", "exclusiveMaximum"))

# Rejected by the beta on ``array`` nodes (Pydantic emits ``maxItems`` for ``Field(max_length=...)``).
_ARRAY_LENGTH_KEYS = frozenset(("minItems", "maxItems", "uniqueItems"))

# Validation-neutral metadata that inflates the beta's schema-complexity score.
_NOISE_KEYS = frozenset(("title", "description", "default", "examples"))

# Maps of user-defined names: ``_NOISE_KEYS`` must not strip a field literally named ``description``.
_PROPERTY_MAP_KEYS = frozenset(("properties", "$defs", "definitions", "patternProperties"))


def harden_anthropic_schema(node: dict[str, JsonValue]) -> dict[str, Any]:
    """Return a copy of the schema ``node`` that the beta endpoint accepts."""
    rejected = _NOISE_KEYS
    if node.get("type") == "integer":
        rejected |= _INTEGER_RANGE_KEYS
    elif node.get("type") == "array":
        rejected |= _ARRAY_LENGTH_KEYS
    hardened: dict[str, JsonValue] = {}
    for key, child in node.items():
        if key in rejected:
            continue
        if key in _PROPERTY_MAP_KEYS and isinstance(child, dict):
            hardened[key] = {name: _harden_value(schema) for name, schema in child.items()}
        else:
            hardened[key] = _harden_value(child)
    if node.get("type") == "object":
        hardened.setdefault("additionalProperties", False)
    return hardened


def _harden_value(child: JsonValue) -> JsonValue:
    if isinstance(child, dict):
        return harden_anthropic_schema(child)
    if isinstance(child, list):
        return [_harden_value(item) for item in child]
    return child
