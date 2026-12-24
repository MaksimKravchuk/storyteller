"""Small NPC helpers shared across the autonomy, memory, and generator paths."""

from __future__ import annotations

import random
from uuid import UUID

from cast.npc.dice import CONTEST_SKILL_MAP, ContestRoll, ContestType, roll_contest
from cast.scene.wait_detection import is_dead, is_incapacitated
from models.game_state import GameState
from models.npc_card import NPCCard

STATUS_DEAD = "dead"


def can_act(npc: NPCCard) -> bool:
    """Return False for dead or incapacitated NPCs (unconscious, tied up, ...)."""
    return not is_dead(npc) and not is_incapacitated(npc.physical_status)


def initialised_scene_witnesses(game_state: GameState) -> list[UUID]:
    """Return UUIDs of scene NPCs with a registered ``NPCCard`` (stubs would leave dangling edges)."""
    scene = game_state.current_scene
    if scene is None:
        return []
    return [snpc.uuid for snpc in scene.npcs_present if snpc.uuid is not None and snpc.uuid in game_state.npcs]


def find_npc_by_name(name: str | None, game_state: GameState) -> NPCCard | None:
    """Look up an NPC by display name (case-insensitive); ``None`` on miss or empty name."""
    if not name:
        return None
    lowered = name.lower()
    return next((npc for npc in game_state.npcs.values() if npc.name.lower() == lowered), None)


def co_located_witness_ids(
    actor: NPCCard,
    target: NPCCard,
    game_state: GameState,
    location_id: UUID | None,
) -> list[UUID]:
    """Return both parties' UUIDs plus every NPC registered at ``location_id`` (if given)."""
    witnesses = {actor.uuid, target.uuid}
    location = game_state.locations.get(location_id) if location_id else None
    if location is not None:
        witnesses.update(location.npcs_present)
    return list(witnesses)


def _contest_skill(npc: NPCCard | None, attribute: str, default_skill: int) -> int:
    """The NPC's contest skill; the player (``None``) always rolls with 0."""
    return 0 if npc is None else npc.get_attribute(attribute, default_skill)


def roll_skill_contest(
    contest_type: ContestType,
    combatants: tuple[NPCCard | None, NPCCard | None],
    default_skill: int = 0,
    _rng: random.Random | None = None,
) -> ContestRoll:
    """Roll ``(actor, target)`` on their ``CONTEST_SKILL_MAP`` skills; ``None`` is the player (skill 0)."""
    actor_attr, target_attr = CONTEST_SKILL_MAP[contest_type]
    return roll_contest(
        contest_type,
        _contest_skill(combatants[0], actor_attr, default_skill),
        _contest_skill(combatants[1], target_attr, default_skill),
        _rng=_rng,
    )


_GUARD_OCCUPATION_KEYWORDS = ("guard", "watch", "sentry", "centurion", "patrol", "legionary")


def is_guard_occupation(occupation: str | None) -> bool:
    """Return ``True`` when the occupation names a watcher-type role (case-insensitive substring)."""
    lowered = (occupation or "").lower()
    return any(keyword in lowered for keyword in _GUARD_OCCUPATION_KEYWORDS)


def resolve_target_uuids(target_names: list[str], game_state: GameState) -> list[UUID]:
    """Resolve target names (NPC names, or roles in the current scene) to NPC UUIDs, one per distinct NPC name."""
    wanted = {target.lower() for target in target_names}
    seats = game_state.current_scene.npcs_present if game_state.current_scene else []
    by_role = {snpc.uuid for snpc in seats if snpc.uuid is not None and snpc.role.lower() in wanted}
    by_name = {uid for uid, npc in game_state.npcs.items() if npc.name.lower() in wanted}
    resolved: dict[str, UUID] = {}
    for uid in by_role | by_name:
        npc = game_state.npcs.get(uid)
        if npc is not None:
            resolved.setdefault(npc.name.lower(), uid)
    return list(resolved.values())


def known_npc_targets(targets: list[str], game_state: GameState) -> list[str]:
    """Keep targets naming a known NPC (name or occupation) or a role in the current scene.

    The rest are objects: item names like "меч" must never turn into NPCs.
    """
    known: set[str] = set()
    for npc in game_state.npcs.values():
        known.add(npc.name.lower())
        if npc.occupation:
            known.add(npc.occupation.lower())
    scene = game_state.current_scene
    if scene is not None:
        known.update(snpc.role.lower() for snpc in scene.npcs_present)
    return [target for target in targets if target.lower() in known]
