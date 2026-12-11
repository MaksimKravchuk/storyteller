"""Small NPC helpers shared across the autonomy, memory, and generator paths.

* :func:`find_npc_by_name` — the single case-insensitive display-name lookup.
* :func:`co_located_witness_ids` — both parties plus everyone at the location.
* :func:`run_sequential` — await one step per item, strictly in order, so two
  NPCs touching the same victim cannot race across an ``await`` point.
"""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from typing import TYPE_CHECKING, TypeVar

if TYPE_CHECKING:
    from uuid import UUID

    from models.game_state import GameState
    from models.npc_card import NPCCard

_ItemT = TypeVar("_ItemT")


def find_npc_by_name(name: str | None, game_state: GameState) -> NPCCard | None:
    """Look up an NPC by display name (case-insensitive); ``None`` on miss or empty name."""
    if not name:
        return None
    lowered = name.lower()
    for npc in game_state.npcs.values():
        if npc.name and npc.name.lower() == lowered:
            return npc
    return None


def co_located_witness_ids(
    actor: NPCCard,
    target: NPCCard,
    game_state: GameState,
    location_id: UUID | None,
) -> list[UUID]:
    """Return both parties' UUIDs plus every NPC registered at ``location_id``.

    With ``location_id=None`` only the two parties are returned — callers
    resolve their own scene/target fallback before calling.
    """
    witnesses = {actor.uuid, target.uuid}
    if location_id is None:
        return list(witnesses)
    location = game_state.locations.get(location_id)
    if location is not None:
        witnesses.update(location.npcs_present)
    return list(witnesses)


async def run_sequential(pending: Sequence[_ItemT], step: Callable[[_ItemT], Awaitable[None]]) -> None:
    """Await ``step(entry)`` for each entry of ``pending`` in order, never concurrently."""
    if not pending:
        return
    await step(pending[0])
    await run_sequential(pending[1:], step)
