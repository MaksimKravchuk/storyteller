"""Small NPC helpers shared across the autonomy, memory, and generator paths.

* :func:`find_npc_by_name` — the single case-insensitive display-name lookup.
* :func:`co_located_witness_ids` — both parties plus everyone at the location.
* :func:`run_sequential` — await one step per item, strictly in order, so two
  NPCs touching the same victim cannot race across an ``await`` point.
* :func:`is_dead` / :func:`can_act` — the one liveness reading of ``physical_status``.
* :func:`initialised_scene_witnesses` — registered NPCs in the current scene.
"""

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
    """Return UUIDs of every initialised NPC in the current scene.

    A scene NPC counts as initialised when its ``uuid`` is set *and* the
    matching ``NPCCard`` is registered. Uninitialised ``SceneNPC`` stubs
    are skipped: they have no graph node yet, so a ``WITNESSED`` edge
    would dangle.
    """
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
