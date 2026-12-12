"""Small NPC helpers shared across the autonomy, memory, and generator paths."""

from __future__ import annotations

from typing import TYPE_CHECKING

from cast.npc.dice import CONTEST_SKILL_MAP, ContestRoll, ContestType, roll_contest
from cast.scene.wait_detection import is_incapacitated

if TYPE_CHECKING:
    import random
    from uuid import UUID

    from models.game_state import GameState
    from models.npc_card import NPCCard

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


GUARD_OCCUPATION_KEYWORDS: frozenset[str] = frozenset(
    (
        "guard",
        "watchman",
        "watch",
        "sentry",
        "centurion",
        "patrol",
        "legionary",
    ),
)


def is_guard_occupation(occupation: str | None) -> bool:
    """Return ``True`` when the occupation names a watcher-type role (case-insensitive substring)."""
    if not occupation:
        return False
    lowered = occupation.lower()
    return any(keyword in lowered for keyword in GUARD_OCCUPATION_KEYWORDS)


def role_matched_uuids(targets_lower: set[str], game_state: GameState) -> set[UUID]:
    """Return UUIDs of scene NPCs whose role matches a target name."""
    scene = game_state.current_scene
    if not scene:
        return set()
    matched: set[UUID] = set()
    for snpc in scene.npcs_present:
        if snpc.uuid is not None and snpc.role.lower() in targets_lower:
            matched.add(snpc.uuid)
    return matched


def name_matched_uuids(targets_lower: set[str], game_state: GameState) -> set[UUID]:
    """Return UUIDs of NPCs whose name matches a target."""
    matched: set[UUID] = set()
    for uid, npc in game_state.npcs.items():
        if npc.name.lower() in targets_lower:
            matched.add(uid)
    return matched


def deduplicate_by_name(uuids: set[UUID], game_state: GameState) -> list[UUID]:
    """De-duplicate NPC UUIDs so each name appears only once."""
    seen: set[str] = set()
    unique_uuids: list[UUID] = []
    for uid in uuids:
        npc = game_state.npcs.get(uid)
        if npc and npc.name.lower() not in seen:
            seen.add(npc.name.lower())
            unique_uuids.append(uid)
    return unique_uuids


def resolve_target_uuids(target_names: list[str], game_state: GameState) -> list[UUID]:
    """Resolve target names to a de-duplicated list of NPC UUIDs."""
    targets_lower = {target.lower() for target in target_names}
    matched = role_matched_uuids(targets_lower, game_state) | name_matched_uuids(targets_lower, game_state)
    return deduplicate_by_name(matched, game_state)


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
