"""Translate portable tool definitions and Pydantic JSON schemas into OpenAI's wire format."""

from __future__ import annotations

import copy
import json
from typing import Any

from pydantic import JsonValue

from llm.message import Tool, ToolCall


def strict_response_format(schema: dict[str, Any], name: str) -> dict[str, Any]:
    """Return the full strict ``response_format`` payload for a Pydantic JSON schema.

    Strict mode strips ``default`` keys, so the LLM must emit every field; Pydantic defaults
    never fill in. Keep that in mind when adding optional fields.
    """
    return {"type": "json_schema", "json_schema": {"name": name, "schema": strict_schema(schema), "strict": True}}


def strict_schema(schema: dict[str, Any]) -> dict[str, Any]:
    """Return a copy of ``schema`` that OpenAI's strict validator accepts.

    It requires ``additionalProperties: false`` on every object, lists every property as
    ``required`` (even ones Pydantic considers optional), and forbids ``default`` keys.
    """
    normalized = copy.deepcopy(schema)
    _make_strict(normalized)
    return normalized


def _make_strict(node: dict[str, Any]) -> None:
    """Recursively normalize a JSON-schema node in place."""
    node.pop("default", None)
    # OpenAI strict mode rejects Pydantic's non-standard ``format: "uuid4"``.
    if node.get("format") == "uuid4":
        node["format"] = "uuid"
    if "properties" in node:
        node["additionalProperties"] = False
        node["required"] = list(node["properties"])
    children: list[dict[str, Any]] = [*node.get("properties", {}).values(), *node.get("$defs", {}).values()]
    if "items" in node:
        children.append(node["items"])
    for composite in ("anyOf", "oneOf", "allOf"):
        children.extend(node.get(composite, []))
    for child in children:
        _make_strict(child)


def wire_tools(tools: tuple[Tool, ...]) -> list[dict[str, Any]]:
    """Translate tool definitions into the OpenAI ``tools`` payload."""
    return [
        {
            "type": "function",
            "function": {
                "name": tool.name,
                "description": tool.description,
                "parameters": strict_schema(tool.parameters_schema),
                "strict": True,
            },
        }
        for tool in tools
    ]


def wire_tool_choice(tool_choice: str) -> str | dict[str, Any]:
    """Translate the portable ``tool_choice`` (a mode or a tool name) into OpenAI's shape."""
    if tool_choice in {"auto", "required", "none"}:
        return tool_choice
    return {"type": "function", "function": {"name": tool_choice}}


def parse_tool_calls(message: Any) -> list[ToolCall]:
    """Extract the function calls of an OpenAI response message."""
    return [
        ToolCall(name=call.function.name, arguments=_decode_arguments(call.function.arguments or "{}"), call_id=call.id)
        for call in message.tool_calls or ()
        if getattr(call, "function", None) is not None  # custom tool calls carry no function
    ]


def _decode_arguments(raw: str) -> dict[str, Any]:
    """Decode a call's JSON ``arguments``; anything but an object is kept as ``{"__raw__": raw}``."""
    try:
        decoded: JsonValue = json.loads(raw)
    except json.JSONDecodeError:
        return {"__raw__": raw}
    return decoded if isinstance(decoded, dict) else {"__raw__": raw}
