"""Mechanical hostility tracking for NPCs under player aggression.

When the Director sees an aggressive player action, it calls
:func:`bump_hostility` on each targeted NPC *before* dialogue runs.
This bumps the NPC's ``hostility_level`` counter, appends an entry to
the ``recent_hostile_actions`` FIFO (capped at 3), and raises
``current_mood`` to the computed floor.

Together these remove the Actor prompt's reliance on the LLM remembering
to emit ``[MOOD: hostile]`` — the mood ratchet becomes deterministic.
The floor mapping is calibrated against
:data:`cast.dice.AGGRESSION_THRESHOLDS`: every non-zero hostility level
lands on a mood with an aggression threshold, so
:class:`cast.director_retaliation.RetaliationHandler` can fire.

:func:`apply_aggressive_turn` is the Director-side bridge: one pass over
the targeted NPCs that bumps hostility and collects the UUIDs now past
the retaliation threshold.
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

# Retaliation kicks in at this level — same threshold the Director uses
# to decide whether to un-skip a combat-engaged NPC from the retaliation
# phase. Keeping the constant here makes the calibration explicit.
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
    """Return the minimum mood for a given hostility level.

    Returns ``None`` for level 0 — no floor is imposed on peaceful NPCs,
    so a guard who has not yet been provoked keeps whatever mood the
    LLM or scene generator assigned.
    """
    for threshold, mood in _MOOD_FLOOR_LADDER:
        if hostility_level >= threshold:
            return mood
    return None


def _effective_mood_floor(npc: NPCCard) -> str | None:
    """Return the strongest mood floor in force for the LLM ``[MOOD:]`` guard.

    Combines the mechanical hostility floor (:func:`mood_floor`) with the
    transient emotional floor (``npc.emotional_mood_floor``). Either may be
    ``None``; the result is the higher of whatever is present on the
    :data:`_MOOD_INTENSITY` ladder, or ``None`` when neither applies.
    """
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
    """Bump ``npc.hostility_level``, append to the FIFO history, raise mood.

    ``severity`` accepts :data:`SEVERITY_LOW` (+1) or :data:`SEVERITY_HIGH`
    (+2). Unknown values fall back to the low-severity bump so the
    counter still moves.

    Mutates the NPCCard in place. ``current_mood`` is only overwritten
    *upward* along the intensity ladder — if the LLM already pushed the
    mood past the computed floor, we leave it alone.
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
    """Render recent hostile actions as a short bullet list for prompts.

    Empty input yields an empty string so callers can decide whether to
    inject the section at all.
    """
    return "\n".join(
        "- Turn {0} ({1}): {2}".format(
            entry.get("turn", "?"),
            entry.get("severity", SEVERITY_LOW),
            entry.get("action", ""),
        )
        for entry in actions
    )


def apply_llm_mood_update(npc: NPCCard, new_mood: str) -> None:
    """Apply an LLM-emitted ``[MOOD:]`` tag with a mood-floor guard.

    The floor is the stronger of two lower bounds: the *mechanical*
    floor from :func:`mood_floor` (player aggression this turn) and the
    *emotional* floor carried on ``npc.emotional_mood_floor`` (the
    deterministic mood derived from charged memory, see
    :func:`cast.emotional_memory.apply_emotional_state`). When both are
    absent the LLM has free rein — it may freely de-escalate, shift
    sideways, or pick any label that fits the scene. Otherwise we reject
    any label that would slide below the floor; without this guard an
    inattentive LLM emitting ``[MOOD: calm]`` right after the NPC was
    ratcheted to ``threatened`` — mechanically *or* by a fresh grudge at
    hostility 0 — would defeat the retaliation path entirely.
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
        # LLM-invented moods (e.g. "stoic") score 0 in ``_MOOD_INTENSITY``
        # and so have no ``AGGRESSION_THRESHOLDS`` entry — if the NPC were
        # ever rolled-for-retaliation with this label, the roll would be
        # silently skipped. That's defended against by the
        # ``bump_hostility`` pre-pass: on the next aggressive turn it
        # resets the mood to a floor label before retaliation runs. We
        # still warn here so operators can see the LLM drift.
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
    """Set ``current_mood`` from the deterministic emotional deriver, floored.

    The emotional derivation (see :func:`cast.emotional_memory.derive_mood`)
    is authoritative for mood at the start of a turn: it overwrites the
    prior label — which may have decayed since last turn — with the freshly
    derived one, then raises it to the mechanical hostility floor so emotion
    can lift mood *above* the floor but the floor set by
    :func:`bump_hostility` is never undercut. The later LLM ``[MOOD:]`` path
    (:func:`apply_llm_mood_update`) stays floor-guarded on top of this.
    """
    npc.current_mood = derived_mood
    floor = mood_floor(npc.hostility_level)
    if floor is not None and _is_stronger_mood(floor, npc.current_mood):
        npc.current_mood = floor


def _is_stronger_mood(candidate: str, current: str) -> bool:
    """Report whether ``candidate`` outranks ``current`` on the hostility ladder.

    Unknown moods score as 0 (peaceful), so any hostile floor overrides
    an LLM-invented label like ``stoic`` or ``confused``.
    """
    candidate_score = _MOOD_INTENSITY.get(candidate.lower(), 0)
    current_score = _MOOD_INTENSITY.get(current.lower(), 0)
    return candidate_score > current_score


def apply_aggressive_turn(
    game_state: GameState,
    target_names: list[str],
    player_action: str,
) -> set[UUID]:
    """Bump hostility on each targeted NPC and return the UUIDs now past the retaliation threshold.

    Single pass: resolves target names through :func:`resolve_target_uuids`
    (which handles both NPC names and scene-NPC roles), mutates
    ``hostility_level`` + ``recent_hostile_actions`` + ``current_mood``
    via :func:`bump_hostility`, and collects the UUIDs whose post-bump
    hostility qualifies them for a forced retaliation roll. Returns an
    empty set when no targets were supplied.
    """
    if not target_names:
        return set()
    force_uuids: set[UUID] = set()
    for uuid in resolve_target_uuids(target_names, game_state):
        npc = game_state.npcs.get(uuid)
        if npc is None:
            # A resolved UUID that no longer lives in game_state.npcs means
            # scene data and the registered NPC map have drifted. Skipping
            # silently would reintroduce the KER-23 failure mode on a
            # different vector (no bump → no retaliation).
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
