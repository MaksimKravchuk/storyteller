"""Async-safe context for capturing AI call logs during a game turn."""

from __future__ import annotations

import contextvars
from typing import Any


class ContextBuffer:
    """A per-turn entry buffer plus a sequence counter, both held in ``ContextVar``s.

    The counter is a one-element list so ``asyncio.gather`` tasks (which copy
    ``ContextVar`` values by reference) share the same mutable counter.
    ``buffer`` and ``counter`` are exposed so callers keep module-level access
    to the underlying ``ContextVar`` objects.
    """

    def __init__(self, buffer_name: str, counter_name: str) -> None:
        self.buffer: contextvars.ContextVar[list[dict[str, Any]] | None] = contextvars.ContextVar(
            buffer_name,
            default=None,
        )
        self.counter: contextvars.ContextVar[list[int] | None] = contextvars.ContextVar(counter_name, default=None)

    def next_sequence(self) -> int:
        """Atomically read and increment the sequence counter.

        Because asyncio is single-threaded, mutating the shared list is safe
        even across tasks created by ``asyncio.gather``.
        """
        counter = self.counter.get() or [0]
        seq = counter[0]
        counter[0] = seq + 1
        return seq

    def reset(self) -> None:
        """Clear the buffer and zero the sequence counter."""
        self.buffer.set([])
        self.counter.set([0])

    def append(self, entry: dict[str, Any]) -> None:
        """Append ``entry`` to the buffer, creating it when unbound."""
        buf = self.buffer.get(None)
        if buf is None:
            buf = []
        buf.append(entry)
        self.buffer.set(buf)

    def drain(self) -> list[dict[str, Any]]:
        """Return accumulated entries and reset the buffer."""
        buf = self.buffer.get(None) or []
        self.buffer.set([])
        return list(buf)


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
