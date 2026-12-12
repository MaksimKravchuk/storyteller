"""Async-safe context for capturing AI call logs during a game turn."""

from __future__ import annotations

import contextvars
from typing import Any

from llm._context_buffer import ContextBuffer

# Set by web request handlers before calling engine methods.
current_session_id: contextvars.ContextVar[str | None] = contextvars.ContextVar("current_session_id", default=None)

# Accumulates log entry dicts during a turn (flushed to DB afterward), plus an
# auto-incrementing counter for ordering LLM calls within a turn.
_calls = ContextBuffer("call_log_buffer", "call_sequence_counter")
call_log_buffer = _calls.buffer
call_sequence_counter = _calls.counter

# Stack of agent names for tracking call chains (parent→child).
agent_stack: contextvars.ContextVar[list[str] | None] = contextvars.ContextVar("agent_stack", default=None)


def next_sequence() -> int:
    """Atomically read and increment the call sequence counter."""
    return _calls.next_sequence()


def reset_buffer() -> None:
    """Clear the buffer and call-chain tracking for a new turn."""
    _calls.reset()
    agent_stack.set([])


def get_and_clear_buffer() -> list[dict[str, Any]]:
    """Return accumulated log entries and reset the buffer."""
    return _calls.drain()
