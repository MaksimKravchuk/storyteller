"""Who lives or works at a place, and who is there right now.

Residency is ``Location.npcs_present`` — NPCs are added on registration
and removed when they die or leave — and presence right now is the
occupation schedule from :mod:`cast.npc_ticker`.

:func:`seat_residents` puts the residents who are there now at the head of a
freshly built scene, dropping Scene Builder roles that re-describe them.
"""

from __future__ import annotations

import re
from uuid import UUID

from cast.npc_ticker import get_schedule_for
from models.game_state import GameState
from models.npc_card import NPCCard
from models.scene import Scene, SceneNPC

_STATUS_DEAD = "dead"
_MAX_RESIDENTS_SEATED = 5


def present_residents(game_state: GameState, location_id: UUID | None) -> list[NPCCard]:
    """Return the NPCs who belong at *location_id* and are there right now.

    People the player has met come first; the list is capped so a place
    that accumulated many background NPCs does not flood every scene.
    """
    time_of_day = game_state.game_time
    residents = [npc for npc in _residents(game_state, location_id) if _is_there_now(npc, time_of_day)]
    residents.sort(key=lambda npc: not _player_has_met(game_state, npc))
    return residents[:_MAX_RESIDENTS_SEATED]


def resident_named(game_state: GameState, location_id: UUID | None, name: str) -> NPCCard | None:
    """Return the living resident of *location_id* called *name*, schedule regardless."""
    wanted = name.strip().lower()
    for npc in _residents(game_state, location_id):
        if npc.name.lower() == wanted and _is_alive(npc):
            return npc
    return None


def is_known_name(game_state: GameState, name: str) -> bool:
    """Return True when some NPC anywhere in the story is called *name*."""
    wanted = name.strip().lower()
    names = {npc.name.lower() for npc in game_state.npcs.values()}
    return wanted in names


def _residents(game_state: GameState, location_id: UUID | None) -> list[NPCCard]:
    location = game_state.locations.get(location_id) if location_id else None
    if location is None:
        return []
    residents: list[NPCCard] = []
    for npc_id in location.npcs_present:
        npc = game_state.npcs.get(npc_id)
        if npc is not None:
            residents.append(npc)
    return residents


def _is_there_now(npc: NPCCard, time_of_day: str) -> bool:
    if not _is_alive(npc):
        return False
    slot = get_schedule_for(npc.occupation).get(time_of_day)
    return slot is None or slot.present


def _is_alive(npc: NPCCard) -> bool:
    return (npc.physical_status or "").lower() != _STATUS_DEAD


def _player_has_met(game_state: GameState, npc: NPCCard) -> bool:
    return npc.uuid in game_state.player.known_npcs or bool(npc.conversation_history)


_ROLE_WORD_MIN = 4
_WORD_RE = re.compile(r"\w+")


def seat_residents(game_state: GameState, scene: Scene) -> None:
    """Put the residents who are there now at the head of ``scene.npcs_present``."""
    seated = {snpc.uuid for snpc in scene.npcs_present if snpc.uuid}
    present = present_residents(game_state, scene.location_id)
    arriving = [npc for npc in present if npc.uuid not in seated]
    if not arriving:
        return
    newcomers = [snpc for snpc in scene.npcs_present if _is_newcomer(snpc, arriving)]
    scene.npcs_present = [_seat_for(npc) for npc in arriving] + newcomers


def _is_newcomer(snpc: SceneNPC, arriving: list[NPCCard]) -> bool:
    """Keep a Scene Builder role unless it re-describes an arriving resident.

    The Scene Builder often lists a resident again as a role ("net-mender
    woman"); generating a card for it would duplicate them.
    """
    return snpc.uuid is not None or not _describes_any(snpc.role, arriving)


def _seat_for(npc: NPCCard) -> SceneNPC:
    return SceneNPC(role=npc.occupation or npc.name, uuid=npc.uuid)


def _describes_any(role: str, npcs: list[NPCCard]) -> bool:
    """Return True when *role* names one of *npcs* or shares a word with their occupation."""
    role_text = role.lower()
    role_words = _significant_words(role_text)
    for npc in npcs:
        name = npc.name.lower()
        if name and name in role_text:
            return True
        if role_words & _significant_words(npc.occupation.lower()):
            return True
    return False


def _significant_words(text: str) -> set[str]:
    words = _WORD_RE.findall(text)
    return {word for word in words if len(word) >= _ROLE_WORD_MIN}
