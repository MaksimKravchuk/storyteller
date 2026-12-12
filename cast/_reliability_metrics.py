"""Per-turn counter for silent fallbacks and validation retries.

A ``ContextVar`` dict shared by the async tasks of one turn (no locks: asyncio is single-threaded).
"""

from __future__ import annotations

import contextvars
from typing import Literal

EventType = Literal["silent_fallback", "validation_retry", "schema_failure", "judge_error"]

_CounterKey = tuple[str, EventType]
_CounterMap = dict[_CounterKey, int]

# Per-turn counter map. ``None`` = not yet initialised (recorders no-op).
reliability_counters: contextvars.ContextVar[_CounterMap | None] = contextvars.ContextVar(
    "reliability_counters",
    default=None,
)


def reset_counters() -> None:
    """Initialise an empty counter map for a new turn."""
    reliability_counters.set({})


def _bump(agent: str, event_type: EventType) -> None:
    """Increment one ``(agent, event_type)`` cell; no-op when uninitialised (tests, pre-turn paths)."""
    counters = reliability_counters.get(None)
    if counters is None:
        return
    key = (agent, event_type)
    counters[key] = counters.get(key, 0) + 1


def record_fallback(agent: str, reason: str) -> None:
    """Record one silent-fallback hit for ``agent`` (``reason`` documents the call site, not part of the key)."""
    assert isinstance(reason, str)
    _bump(agent, "silent_fallback")


def record_retry(agent: str, attempt: int) -> None:
    """Record one validation retry for ``agent`` (``attempt`` is not part of the key)."""
    assert attempt >= 0
    _bump(agent, "validation_retry")


def record_judge_error(agent: str, attempt: int) -> None:
    """Record one judge JSON-parse failure for ``agent`` (``attempt`` is not part of the key)."""
    assert attempt >= 1
    _bump(agent, "judge_error")


def snapshot_counters() -> dict[tuple[str, str], int]:
    """Return a copy of the current counter map (empty when uninitialised), keyed by plain strings."""
    counters = reliability_counters.get(None)
    if counters is None:
        return {}
    return {(agent, event_type): count for (agent, event_type), count in counters.items()}
