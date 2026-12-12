"""Dice contests (d20 + bonus vs d20 + bonus) and the mood-based NPC aggression check."""

from __future__ import annotations

import contextvars
import random
import types
import zlib
from dataclasses import dataclass
from enum import Enum
from typing import Any
from uuid import UUID

from llm.turn_event_logger import record_turn_event


_D20 = 20

# Benchmark-only deterministic-dice seam: production never sets a base, so each roll uses a fresh RNG.
# NPC turns roll inside ``asyncio.gather``; a shared RNG would make rolls depend on completion order,
# so ``seed_task_dice`` gives each task its own stream keyed on the NPC uuid.
_dice_seed_base: contextvars.ContextVar[int | None] = contextvars.ContextVar(
    "dice_seed_base",
    default=None,
)
_task_rng: contextvars.ContextVar[random.Random | None] = contextvars.ContextVar(
    "dice_task_rng",
    default=None,
)


def set_dice_seed_base(base: int | None) -> None:
    """Install (or clear, with ``None``) the benchmark-only dice seed base; resets any per-task RNG."""
    _dice_seed_base.set(base)
    _task_rng.set(None)


def seed_task_dice(key: str) -> None:
    """Give the current task its own base-derived RNG keyed on ``key`` (no-op when unseeded)."""
    base = _dice_seed_base.get()
    if base is None:
        return
    digest = zlib.crc32("{0}:{1}".format(base, key).encode())
    _task_rng.set(random.Random(digest))


def _active_rng() -> random.Random:
    task = _task_rng.get()
    if task is not None:
        return task
    base = _dice_seed_base.get()
    if base is None:
        return random.Random()
    # Seeded but non-gathered paths (e.g. the off-scene ticker): one base-only stream per context.
    seeded = random.Random(base)
    _task_rng.set(seeded)
    return seeded


# Minimum d20 roll for an NPC in this mood to retaliate; unlisted moods never retaliate.
AGGRESSION_THRESHOLDS: types.MappingProxyType[str, int] = types.MappingProxyType(
    {
        "hostile": 5,
        "enraged": 3,
        "furious": 3,
        "angry": 8,
        "threatened": 10,
        "irritated": 13,
        "suspicious": 15,
    }
)


class ContestType(Enum):
    """Categories of contested actions."""

    COMBAT = "combat"
    PERSUASION = "persuasion"
    DECEPTION = "deception"
    INTIMIDATION = "intimidation"
    STEALTH = "stealth"


class ContestOutcome(Enum):
    """Possible outcomes of a contested roll (see :func:`_determine_contest_outcome`)."""

    ACTOR_DOMINATES = "actor_dominates"
    ACTOR_SUCCEEDS = "actor_succeeds"
    TARGET_RESISTS = "target_resists"
    TARGET_DOMINATES = "target_dominates"


# ContestType → (actor_skill_attr, target_skill_attr); STEALTH is opposed by perception.
CONTEST_SKILL_MAP: types.MappingProxyType[ContestType, tuple[str, str]] = types.MappingProxyType(
    {
        ContestType.COMBAT: ("combat_skill", "combat_skill"),
        ContestType.PERSUASION: ("persuasion_skill", "persuasion_skill"),
        ContestType.DECEPTION: ("deception_skill", "deception_skill"),
        ContestType.INTIMIDATION: ("intimidation_skill", "intimidation_skill"),
        ContestType.STEALTH: ("stealth_skill", "perception_skill"),
    }
)

_COMBAT_DESCRIPTIONS: types.MappingProxyType[ContestOutcome, str] = types.MappingProxyType(
    {
        ContestOutcome.TARGET_DOMINATES: (
            "The target overpowers the attacker — they counterattack, pin them down, or deliver a decisive blow."
        ),
        ContestOutcome.TARGET_RESISTS: (
            "The target successfully defends — they block the attack, shove the attacker back, or dodge and retaliate."
        ),
        ContestOutcome.ACTOR_SUCCEEDS: (
            "The attacker's strike lands — the target takes a hit, stumbles, loses their weapon, or is knocked back."
        ),
        ContestOutcome.ACTOR_DOMINATES: (
            "The attacker completely overwhelms the target — a devastating "
            "blow, the target is knocked out, disarmed, or badly hurt."
        ),
    }
)

_SOCIAL_DESCRIPTIONS: types.MappingProxyType[ContestOutcome, str] = types.MappingProxyType(
    {
        ContestOutcome.TARGET_DOMINATES: (
            "The target sees through the attempt completely and turns it against the actor."
        ),
        ContestOutcome.TARGET_RESISTS: ("The target resists — they are unconvinced, suspicious, or unmoved."),
        ContestOutcome.ACTOR_SUCCEEDS: (
            "The actor's attempt partially works — the target is swayed, fooled, or shaken, but not fully."
        ),
        ContestOutcome.ACTOR_DOMINATES: (
            "The actor's attempt succeeds completely — the target is fully convinced, deceived, or intimidated."
        ),
    }
)

_STEALTH_DESCRIPTIONS: types.MappingProxyType[ContestOutcome, str] = types.MappingProxyType(
    {
        ContestOutcome.TARGET_DOMINATES: ("The target spots the actor immediately and reacts decisively."),
        ContestOutcome.TARGET_RESISTS: ("The target notices something suspicious — the actor is partially detected."),
        ContestOutcome.ACTOR_SUCCEEDS: ("The actor moves unseen, though not perfectly — they pass unnoticed for now."),
        ContestOutcome.ACTOR_DOMINATES: ("The actor is completely invisible to the target — a flawless stealth."),
    }
)


def _get_descriptions(contest_type: ContestType) -> types.MappingProxyType[ContestOutcome, str]:
    if contest_type == ContestType.COMBAT:
        return _COMBAT_DESCRIPTIONS
    if contest_type == ContestType.STEALTH:
        return _STEALTH_DESCRIPTIONS
    return _SOCIAL_DESCRIPTIONS


@dataclass(frozen=True)
class ContestRoll:
    """Result of a contested dice roll."""

    contest_type: ContestType
    outcome: ContestOutcome
    actor_roll: int
    target_roll: int
    actor_bonus: int
    target_bonus: int

    @property
    def description(self) -> str:
        """Human-readable description of the outcome for prompt injection."""
        return _get_descriptions(self.contest_type)[self.outcome]


@dataclass(frozen=True)
class NPCAction:
    """Result of an NPC's autonomous turn — wraps an optional :class:`ContestRoll`.

    ``action_type`` is a plain ``str``: it comes from LLM JSON and is validated at the ``cast.npc_turn`` boundary.
    """

    npc_uuid: UUID
    npc_name: str
    action_description: str
    action_type: str
    target: str | None
    contest_roll: ContestRoll | None


@dataclass(frozen=True)
class AggressionRoll:
    """Result of an NPC aggression check after mood change."""

    will_attack: bool
    roll: int
    threshold: int
    mood: str


def roll_aggression(mood: str, _rng: random.Random | None = None) -> AggressionRoll | None:
    """Roll 1d20 to decide whether an NPC with *mood* retaliates; ``None`` for moods without a threshold."""
    threshold = AGGRESSION_THRESHOLDS.get(mood.lower())
    if threshold is None:
        return None
    rng = _rng or _active_rng()
    roll = rng.randint(1, _D20)
    return AggressionRoll(
        will_attack=roll >= threshold,
        roll=roll,
        threshold=threshold,
        mood=mood.lower(),
    )


def _determine_contest_outcome(diff: int) -> ContestOutcome:
    """Map ``diff = target_total - actor_total`` to an outcome (±5 bands)."""
    if diff >= 5:
        return ContestOutcome.TARGET_DOMINATES
    if diff >= 0:
        return ContestOutcome.TARGET_RESISTS
    if diff >= -5:
        return ContestOutcome.ACTOR_SUCCEEDS
    return ContestOutcome.ACTOR_DOMINATES


def roll_contest(
    contest_type: ContestType,
    actor_skill: int,
    target_skill: int,
    _rng: random.Random | None = None,
) -> ContestRoll:
    """Roll 1d20 per side plus skill bonuses (0-10; the player is the actor with skill 0) and resolve the outcome."""
    rng = _rng or _active_rng()
    actor_roll = rng.randint(1, _D20)
    target_roll = rng.randint(1, _D20)

    diff = (target_roll + target_skill) - (actor_roll + actor_skill)
    return ContestRoll(
        contest_type=contest_type,
        outcome=_determine_contest_outcome(diff),
        actor_roll=actor_roll,
        target_roll=target_roll,
        actor_bonus=actor_skill,
        target_bonus=target_skill,
    )


def contest_roll_to_dict(roll: ContestRoll) -> dict[str, Any]:
    """Serialize a :class:`ContestRoll` to a JSON-safe dict."""
    return {
        "contest_type": roll.contest_type.value,
        "outcome": roll.outcome.value,
        "actor_roll": roll.actor_roll,
        "target_roll": roll.target_roll,
        "actor_bonus": roll.actor_bonus,
        "target_bonus": roll.target_bonus,
        "description": roll.description,
    }


def aggression_roll_to_dict(roll: AggressionRoll) -> dict[str, Any]:
    """Serialize an :class:`AggressionRoll` to a JSON-safe dict."""
    return {
        "will_attack": roll.will_attack,
        "roll": roll.roll,
        "threshold": roll.threshold,
        "mood": roll.mood,
    }


def record_npc_contest_event(
    contest_roll: ContestRoll,
    npc: Any,
    action_type: str,
    target_name: str,
) -> None:
    """Emit a ``dice_contest`` turn event for an NPC-initiated contest."""
    record_turn_event(
        "dice_contest",
        {
            **contest_roll_to_dict(contest_roll),
            "actor_npc_name": npc.name,
            "action_type": action_type,
            "target_name": target_name,
        },
        npc_id=getattr(npc, "uuid", None),
    )
