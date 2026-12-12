"""OpenAI wire-format translation helpers for tools and strict schemas."""

from __future__ import annotations

import copy
import json
from typing import Any

from llm.message import Tool, ToolCall

_KEY_TYPE = "type"
_TYPE_JSON_SCHEMA = "json_schema"
_TYPE_FUNCTION = "function"

_WireToolsList = list[dict[str, Any]]


class _StrictSchemaNormalizer:
    """Convert a Pydantic JSON schema into OpenAI's strict ``response_format`` envelope.

    OpenAI's strict validator requires ``additionalProperties: false`` on
    every object, lists every defined property as ``required`` (even ones
    Pydantic considered optional), and forbids ``default`` keys.
    """

    _composites: tuple[str, ...] = ("anyOf", "oneOf", "allOf")

    @classmethod
    def wrap(cls, schema: dict[str, Any], name: str) -> dict[str, Any]:
        """Return the full ``{"type": "json_schema", ...}`` payload.

        Strict mode strips ``default`` keys, so the LLM must emit every field; Pydantic defaults
        never fill in. Keep that in mind when adding optional fields.
        """
        return {
            _KEY_TYPE: _TYPE_JSON_SCHEMA,
            _TYPE_JSON_SCHEMA: {
                "name": name,
                "schema": cls.normalize(schema),
                "strict": True,
            },
        }

    @classmethod
    def normalize(cls, schema: dict[str, Any]) -> dict[str, Any]:
        """Return a strict-normalized deep copy of *schema* (the input is never mutated)."""
        normalized = copy.deepcopy(schema)
        cls._walk(normalized)
        return normalized

    @classmethod
    def _walk(cls, node: Any) -> None:
        """Recursively normalize a JSON-schema node in place."""
        if not isinstance(node, dict):
            return
        node.pop("default", None)
        # OpenAI strict mode rejects Pydantic's non-standard ``format: "uuid4"``.
        if node.get("format") == "uuid4":
            node["format"] = "uuid"
        properties = node.get("properties")
        if isinstance(properties, dict):
            node["additionalProperties"] = False
            node["required"] = list(properties)
        for child in cls._child_schemas(node):
            cls._walk(child)

    @classmethod
    def _child_schemas(cls, node: dict[str, Any]) -> list[Any]:
        """Collect nested schemas: properties, array ``items``, ``$defs`` and composite branches."""
        children: list[Any] = [node.get("items")]
        for container in (node.get("properties"), node.get("$defs")):
            if isinstance(container, dict):
                children.extend(container.values())
        for composite_key in cls._composites:
            composite = node.get(composite_key)
            if isinstance(composite, list):
                children.extend(composite)
        return children


def _build_wire_tools(tools: tuple[Tool, ...] | None) -> _WireToolsList | None:
    """Translate tool definitions into the OpenAI ``tools`` payload (``None`` omits the key)."""
    if not tools:
        return None
    return [_wire_tool_entry(tool) for tool in tools]


def _build_wire_tool_choice(tool_choice: str | None) -> Any:
    """Translate the portable ``tool_choice`` (a mode or a tool name) into OpenAI's shape."""
    if tool_choice is None:
        return None
    if tool_choice in {"auto", "required", "none"}:
        return tool_choice
    name_entry: dict[str, Any] = {"name": tool_choice}
    return {_KEY_TYPE: _TYPE_FUNCTION, _TYPE_FUNCTION: name_entry}


def _parse_response_tool_calls(choice: Any) -> list[ToolCall]:
    """Extract ``ToolCall`` objects from an OpenAI choice, decoding JSON ``arguments``.

    Malformed JSON becomes ``{"__raw__": <string>}`` instead of crashing.
    """
    raw_calls = getattr(choice.message, "tool_calls", None) or []
    parsed = [_build_tool_call_obj(raw) for raw in raw_calls]
    return [call for call in parsed if call is not None]


def _wire_tool_entry(tool: Tool) -> dict[str, Any]:
    """Build one ``{"type": "function", ...}`` entry for OpenAI."""
    return {
        _KEY_TYPE: _TYPE_FUNCTION,
        _TYPE_FUNCTION: {
            "name": tool.name,
            "description": tool.description,
            "parameters": _StrictSchemaNormalizer.normalize(tool.parameters_schema),
            "strict": True,
        },
    }


def _build_tool_call_obj(raw: Any) -> ToolCall | None:
    """Build one :class:`ToolCall` from an OpenAI SDK tool-call object."""
    fn = getattr(raw, _TYPE_FUNCTION, None)
    if fn is None:
        return None
    arguments_str = fn.arguments or "{}"
    try:
        arguments = json.loads(arguments_str)
    except json.JSONDecodeError:
        arguments = {"__raw__": arguments_str}
    return ToolCall(
        name=fn.name,
        arguments=arguments if isinstance(arguments, dict) else {"__raw__": arguments_str},
        call_id=getattr(raw, "id", None),
    )
