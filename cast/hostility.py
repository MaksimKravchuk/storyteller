"""Mechanical hostility tracking for NPCs under player aggression.

Aggressive player actions bump each target's ``hostility_level`` before dialogue
runs and ratchet ``current_mood`` up to a deterministic floor. The floor ladder is
calibrated against :data:`cast.dice.AGGRESSION_THRESHOLDS` so every non-zero
level lands on a mood that can trigger retaliation.
"""

from __future__ import annotations

import types
from uuid import UUID

from cast.director_dialogue_helpers import resolve_target_uuids
from llm.turn_event_logger import record_turn_event
from loguru import logger
from models.game_state import GameState
from models.npc_card import NPCCard

_HISTORY_CAP = 3
_LEVEL_CAP = 10

SEVERITY_LOW = "low"
SEVERITY_HIGH = "high"

# Hostility level at which a forced retaliation roll kicks in.
RETALIATION_THRESHOLD = 3

_SEVERITY_BUMPS: types.MappingProxyType[str, int] = types.MappingProxyType(
    {
        SEVERITY_LOW: 1,
        SEVERITY_HIGH: 2,
    }
)

_MOOD_FLOOR_LADDER: tuple[tuple[int, str], ...] = (
    (9, "enraged"),
    (7, "hostile"),
    (5, "angry"),
    (3, "threatened"),
    (1, "irritated"),
)

_MOOD_INTENSITY: types.MappingProxyType[str, int] = types.MappingProxyType(
    {
        "neutral": 0,
        "happy": 0,
        "calm": 0,
        "content": 0,
        "suspicious": 1,
        "irritated": 2,
        "threatened": 3,
        "angry": 4,
        "hostile": 5,
        "furious": 6,
        "enraged": 7,
    }
)


def mood_floor(hostility_level: int) -> str | None:
    """Return the minimum mood for a hostility level, or ``None`` at level 0."""
    for threshold, mood in _MOOD_FLOOR_LADDER:
        if hostility_level >= threshold:
            return mood
    return None


def _effective_mood_floor(npc: NPCCard) -> str | None:
    """Return the stronger of the hostility floor and the emotional floor, or ``None``."""
    candidates = [
        candidate for candidate in (mood_floor(npc.hostility_level), npc.emotional_mood_floor) if candidate is not None
    ]
    if not candidates:
        return None
    return max(candidates, key=lambda mood: _MOOD_INTENSITY.get(mood.lower(), 0))


def bump_hostility(
    npc: NPCCard,
    *,
    turn: int,
    player_action: str,
    severity: str = SEVERITY_LOW,
) -> None:
    """Bump ``npc.hostility_level``, append to the FIFO history, and raise mood to the floor.

    Unknown ``severity`` falls back to the low bump; mood is only ever raised, never lowered.
    """
    bump = _SEVERITY_BUMPS.get(severity)
    if bump is None:
        # Unknown severity strings (typos, migrations) would otherwise halve
        # the bump silently — log so the mismatch is visible in turn events.
        record_turn_event(
            "hostility_unknown_severity",
            {"severity": severity, "npc_name": npc.name},
            npc_id=npc.uuid,
        )
        bump = _SEVERITY_BUMPS[SEVERITY_LOW]
    npc.hostility_level = min(npc.hostility_level + bump, _LEVEL_CAP)

    history = list(npc.recent_hostile_actions)
    history.append(
        {
            "turn": str(turn),
            "action": player_action,
            "severity": severity,
        },
    )
    npc.recent_hostile_actions = history[-_HISTORY_CAP:]

    floor = mood_floor(npc.hostility_level)
    if floor is not None and _is_stronger_mood(floor, npc.current_mood):
        npc.current_mood = floor


def format_hostile_actions_summary(actions: list[dict[str, str]]) -> str:
    """Render recent hostile actions as a bullet list for prompts ("" when empty)."""
    return "\n".join(
        "- Turn {0} ({1}): {2}".format(
            entry.get("turn", "?"),
            entry.get("severity", SEVERITY_LOW),
            entry.get("action", ""),
        )
        for entry in actions
    )


def apply_llm_mood_update(npc: NPCCard, new_mood: str) -> None:
    """Apply an LLM-emitted ``[MOOD:]`` tag, rejecting labels below the effective mood floor.

    Without the guard an LLM emitting ``[MOOD: calm]`` right after a ratchet would defeat retaliation.
    """
    floor = _effective_mood_floor(npc)
    if floor is not None and _is_stronger_mood(floor, new_mood):
        record_turn_event(
            "hostility_mood_downgrade_blocked",
            {
                "npc_name": npc.name,
                "attempted_mood": new_mood,
                "floor_mood": floor,
                "hostility_level": npc.hostility_level,
            },
            npc_id=npc.uuid,
        )
        return
    if new_mood.lower() not in _MOOD_INTENSITY:
        # Invented moods have no aggression threshold; the next ``bump_hostility``
        # resets them to a floor label before retaliation runs. Warn to surface drift.
        logger.warning(
            "Actor {} ({}) emitted unknown mood {!r}; will be overridden on next hostility bump.",
            npc.name,
            npc.uuid,
            new_mood,
        )
        record_turn_event(
            "hostility_mood_unknown",
            {"npc_name": npc.name, "attempted_mood": new_mood},
            npc_id=npc.uuid,
        )
    npc.current_mood = new_mood


def apply_derived_mood(npc: NPCCard, derived_mood: str) -> None:
    """Overwrite ``current_mood`` with the emotionally derived mood, never below the hostility floor."""
    npc.current_mood = derived_mood
    floor = mood_floor(npc.hostility_level)
    if floor is not None and _is_stronger_mood(floor, npc.current_mood):
        npc.current_mood = floor


def _is_stronger_mood(candidate: str, current: str) -> bool:
    """Report whether ``candidate`` outranks ``current`` on the hostility ladder (unknown moods score 0)."""
    candidate_score = _MOOD_INTENSITY.get(candidate.lower(), 0)
    current_score = _MOOD_INTENSITY.get(current.lower(), 0)
    return candidate_score > current_score


def apply_aggressive_turn(
    game_state: GameState,
    target_names: list[str],
    player_action: str,
) -> set[UUID]:
    """Bump hostility on each targeted NPC and return the UUIDs now past the retaliation threshold."""
    if not target_names:
        return set()
    force_uuids: set[UUID] = set()
    for uuid in resolve_target_uuids(target_names, game_state):
        npc = game_state.npcs.get(uuid)
        if npc is None:
            # Scene data and the NPC map drifted; record it, since no bump means no retaliation.
            record_turn_event(
                "hostility_resolve_miss",
                {"targets": list(target_names), "turn": game_state.turn_count},
                npc_id=uuid,
            )
            continue
        bump_hostility(
            npc,
            turn=game_state.turn_count,
            player_action=player_action,
            severity=SEVERITY_HIGH,
        )
        if npc.hostility_level >= RETALIATION_THRESHOLD:
            force_uuids.add(uuid)
    return force_uuids
