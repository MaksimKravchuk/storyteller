from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


class Role(Enum):
    """Message roles for LLM conversations."""

    SYSTEM = "system"
    USER = "user"
    ASSISTANT = "assistant"


@dataclass
class Message:
    """A single message in a conversation."""

    role: Role
    body: str


@dataclass(frozen=True)
class Tool:
    """A single tool the model may invoke.

    Callers pass the raw Pydantic JSON schema; provider clients apply any strict-mode normalization.
    """

    name: str
    description: str
    parameters_schema: dict[str, Any]


@dataclass
class ToolCall:
    """A single tool invocation returned by the model, with decoded ``arguments``."""

    name: str
    arguments: dict[str, Any] = field(default_factory=dict)
    call_id: str | None = None


@dataclass(frozen=True)
class OutputFormat:
    """Output-shape controls for a single LLM call.

    ``response_format`` (legacy provider dict) and ``schema`` (strict structured output; providers
    must honor it or raise ``NotImplementedError``) are mutually exclusive. Tool calls arrive on
    :attr:`LLMResponse.tool_calls`; ``tool_choice`` is ``"auto"``, ``"required"`` or a tool name.
    """

    response_format: dict[str, Any] | None = None
    schema: dict[str, Any] | None = None
    schema_name: str | None = None
    tools: tuple[Tool, ...] | None = None
    tool_choice: str | None = None


@dataclass
class LLMResponse:
    """Response from an LLM provider; ``body`` may be empty when the model only called tools."""

    body: str
    usage: dict[str, int] = field(default_factory=dict)
    model: str = ""
    tool_calls: list[ToolCall] = field(default_factory=list)
