"""ContextVar-backed turn buffer shared by the call and turn-event loggers."""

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
        self.counter: contextvars.ContextVar[list[int]] = contextvars.ContextVar(counter_name, default=[0])

    def next_sequence(self) -> int:
        """Atomically read and increment the sequence counter.

        Because asyncio is single-threaded, mutating the shared list is safe
        even across tasks created by ``asyncio.gather``.
        """
        counter = self.counter.get([0])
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
