"""Who lives or works at a place (``Location.npcs_present``) and who is there now (occupation schedule)."""

from __future__ import annotations

import re
from uuid import UUID

from cast.scene.schedule import is_on_shift
from cast.scene.wait_detection import is_dead
from models.game_state import GameState
from models.npc_card import NPCCard
from models.scene import Scene, SceneNPC

_MAX_RESIDENTS_SEATED = 5


def present_residents(game_state: GameState, location_id: UUID | None) -> list[NPCCard]:
    """Return the NPCs who belong at *location_id* and are there right now.

    People the player has met come first; the list is capped so a place
    that accumulated many background NPCs does not flood every scene.
    """
    residents = [
        npc
        for npc in _residents(game_state, location_id)
        if not is_dead(npc) and is_on_shift(npc.occupation, game_state.game_time)
    ]
    residents.sort(key=lambda npc: not _player_has_met(game_state, npc))
    return residents[:_MAX_RESIDENTS_SEATED]


def resident_named(game_state: GameState, location_id: UUID | None, name: str) -> NPCCard | None:
    """Return the living resident of *location_id* called *name*, schedule regardless."""
    wanted = name.strip().lower()
    residents = _residents(game_state, location_id)
    return next((npc for npc in residents if npc.name.lower() == wanted and not is_dead(npc)), None)


def is_known_name(game_state: GameState, name: str) -> bool:
    """Return True when some NPC anywhere in the story is called *name*."""
    wanted = name.strip().lower()
    return any(npc.name.lower() == wanted for npc in game_state.npcs.values())


def _residents(game_state: GameState, location_id: UUID | None) -> list[NPCCard]:
    location = game_state.locations.get(location_id) if location_id else None
    if location is None:
        return []
    return [game_state.npcs[npc_id] for npc_id in location.npcs_present if npc_id in game_state.npcs]


def _player_has_met(game_state: GameState, npc: NPCCard) -> bool:
    return npc.uuid in game_state.player.known_npcs or bool(npc.conversation_history)


_ROLE_WORD_MIN = 4


def seat_residents(game_state: GameState, scene: Scene) -> None:
    """Put the residents who are there now at the head of ``scene.npcs_present``."""
    seated = {snpc.uuid for snpc in scene.npcs_present}
    arriving = [npc for npc in present_residents(game_state, scene.location_id) if npc.uuid not in seated]
    if not arriving:
        return
    # The Scene Builder often lists a resident again as a role ("net-mender
    # woman"); generating a card for it would duplicate them, so it is dropped.
    newcomers = [
        snpc for snpc in scene.npcs_present if snpc.uuid is not None or not _describes_any(snpc.role, arriving)
    ]
    scene.npcs_present = [seat_for(npc) for npc in arriving] + newcomers


def seat_for(npc: NPCCard) -> SceneNPC:
    """Build the scene entry for a generated NPC."""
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
    return set(re.findall(rf"\w{{{_ROLE_WORD_MIN},}}", text))
