"""Async-safe context for capturing structured turn events (dice, items, …).

Mirrors :mod:`llm.call_logger` so the admin dashboard can render producer outputs without
regex-parsing prompt text.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from llm.call_logger import ContextBuffer, agent_stack, current_session_id

_TurnEventEntry = dict[str, Any]

# Accumulates structured turn events during a turn (flushed to DB afterward),
# plus a counter for ordering events within a turn.
_events = ContextBuffer("turn_event_buffer", "turn_event_sequence_counter")
turn_event_buffer = _events.buffer
turn_event_sequence_counter = _events.counter


def reset_events() -> None:
    """Clear the turn-event buffer and sequence counter for a new turn."""
    _events.reset()


def get_and_clear_events() -> list[_TurnEventEntry]:
    """Return accumulated turn events and reset the buffer."""
    return _events.drain()


def _current_agent_name() -> str | None:
    """Return the top-of-stack agent name, or None when no agent is active."""
    stack = agent_stack.get(None) or []
    if not stack:
        return None
    return stack[-1]


def record_turn_event(
    event_type: str,
    payload: dict[str, Any],
    *,
    npc_id: UUID | None = None,
    agent_name: str | None = None,
) -> None:
    """Append a structured event to the turn buffer; no-op when no session is bound."""
    if current_session_id.get(None) is None:
        return
    _events.append(
        {
            "event_type": event_type,
            "agent_name": agent_name or _current_agent_name(),
            "npc_id": None if npc_id is None else str(npc_id),
            "payload": payload,
            "sequence": _events.next_sequence(),
        },
    )
