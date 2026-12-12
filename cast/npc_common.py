"""Small NPC helpers shared across the autonomy, memory, and generator paths."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Sequence
from typing import TYPE_CHECKING, TypeVar

from cast.wait_detection import is_incapacitated

if TYPE_CHECKING:
    from uuid import UUID

    from models.game_state import GameState
    from models.npc_card import NPCCard

_ItemT = TypeVar("_ItemT")

STATUS_DEAD = "dead"


def is_dead(npc: NPCCard) -> bool:
    """Return True when the NPC's ``physical_status`` reads ``dead`` (case-insensitive)."""
    return (npc.physical_status or "").lower() == STATUS_DEAD


def can_act(npc: NPCCard) -> bool:
    """Return False for dead or incapacitated NPCs (unconscious, tied up, ...)."""
    return not is_dead(npc) and not is_incapacitated(npc.physical_status)


def initialised_scene_witnesses(game_state: GameState) -> list[UUID]:
    """Return UUIDs of scene NPCs with a registered ``NPCCard`` (stubs would leave dangling edges)."""
    scene = game_state.current_scene
    if scene is None:
        return []
    registered = game_state.npcs
    candidates = (snpc.uuid for snpc in scene.npcs_present)
    return [uid for uid in candidates if uid is not None and uid in registered]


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
    """Return both parties' UUIDs plus every NPC registered at ``location_id`` (if given)."""
    witnesses = {actor.uuid, target.uuid}
    if location_id is None:
        return list(witnesses)
    location = game_state.locations.get(location_id)
    if location is not None:
        witnesses.update(location.npcs_present)
    return list(witnesses)


async def run_sequential(pending: Sequence[_ItemT], step: Callable[[_ItemT], Awaitable[None]]) -> None:
    """Await ``step(entry)`` for each entry in order, never concurrently (avoids races on shared victims)."""
    if not pending:
        return
    await step(pending[0])
    await run_sequential(pending[1:], step)
