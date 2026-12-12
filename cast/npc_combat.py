"""Contest outcomes for autonomous NPC actions: prediction, memory, commit.

When an NPC's autonomous action lands a contest, dice — not the LLM —
decide whether the target is hurt, killed, or unmoved.
:func:`predict_contest_outcome` is pure; :func:`commit_outcome` mutates the
target (and seeds a grudge if it survives); :func:`persist_combat_memory`
writes a LOCAL knowledge-graph node — both combatants' names, the attack
verb and the resolution clause — with co-located NPCs as witnesses.
:func:`apply_contest_aftermath` runs the three in the only safe order.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from uuid import UUID

from cast import npc_common, npc_social_events, scene_log
from cast.dice import ContestOutcome, ContestRoll, ContestType
from knowledge import (
    charge as charge_presets,
    memory_slots as slots_mod,
    node as node_mod,
    salience as salience_presets,
)
from knowledge.memory import MemoryEvent, MemoryManager
from models.game_state import GameState
from models.npc_card import NPCCard

_STATUS_DEAD = "dead"
_STATUS_WOUNDED = "wounded"
_MOOD_FRIGHTENED = "frightened"


class OutcomeKind(str, Enum):
    """Which target field the predicted outcome mutates."""

    PHYSICAL = "physical"
    MOOD = "mood"


@dataclass(frozen=True)
class PredictedOutcome:
    """Pure-function prediction of how a contest changes its target.

    ``kind`` distinguishes a physical_status change from a current_mood
    change — used by the memory writer to pick the right verb
    ("attacked" vs "intimidated") so persisted events read truthfully.
    """

    new_value: str
    kind: OutcomeKind


def _combat_outcome(outcome: ContestOutcome) -> PredictedOutcome | None:
    if outcome is ContestOutcome.ACTOR_DOMINATES:
        return PredictedOutcome(_STATUS_DEAD, OutcomeKind.PHYSICAL)
    if outcome is ContestOutcome.ACTOR_SUCCEEDS:
        return PredictedOutcome(_STATUS_WOUNDED, OutcomeKind.PHYSICAL)
    return None


def _intimidation_outcome(outcome: ContestOutcome) -> PredictedOutcome | None:
    if outcome is ContestOutcome.ACTOR_DOMINATES:
        return PredictedOutcome(_MOOD_FRIGHTENED, OutcomeKind.MOOD)
    return None


def predict_contest_outcome(contest_roll: ContestRoll | None) -> PredictedOutcome | None:
    """Pure prediction: what new state would the dice produce, if any?

    Returns ``None`` when the dice don't dictate a state change (target
    resisted, no roll, contest type that doesn't mutate state).
    """
    if contest_roll is None:
        return None
    if contest_roll.contest_type is ContestType.COMBAT:
        return _combat_outcome(contest_roll.outcome)
    if contest_roll.contest_type is ContestType.INTIMIDATION:
        return _intimidation_outcome(contest_roll.outcome)
    return None


def commit_outcome(actor: NPCCard, target: NPCCard, predicted: PredictedOutcome, turn: int | None = None) -> None:
    """Apply a predicted outcome to the target and, if it survives, its grudge against ``actor``."""
    if predicted.kind is OutcomeKind.PHYSICAL:
        target.physical_status = predicted.new_value
    elif predicted.kind is OutcomeKind.MOOD:
        target.current_mood = predicted.new_value
    if predicted.new_value != _STATUS_DEAD:
        npc_social_events.apply_social_consequence(actor, target, npc_social_events.EVENT_HARM, turn)


_RESOLUTION_CLAUSE: MappingProxyType[tuple[OutcomeKind, str], str] = MappingProxyType(
    {
        (OutcomeKind.PHYSICAL, "dead"): "attacked and killed {target} with a lethal blow",
        (OutcomeKind.PHYSICAL, "wounded"): "attacked and wounded {target} in a non-lethal hit",
        (OutcomeKind.MOOD, "frightened"): "intimidated {target} into submission",
    },
)
_ACTION_BY_KIND: MappingProxyType[tuple[OutcomeKind, str], str] = MappingProxyType(
    {
        (OutcomeKind.PHYSICAL, "dead"): "killed",
        (OutcomeKind.PHYSICAL, "wounded"): "attacked",
        (OutcomeKind.MOOD, "frightened"): "intimidated",
    },
)


@dataclass(frozen=True)
class CombatEvent:
    """Inputs for :func:`persist_combat_memory`.

    Bundling keeps the signature within the WPS function-argument
    budget. ``location_id=None`` falls back to the current scene's
    location; off-scene callers (the background ticker) pass the
    actor's own location id. ``kind`` and ``new_value`` together pick
    the resolution clause in the persisted event text — physical+dead
    reads as a lethal kill, physical+wounded as a non-lethal hit, and
    mood+frightened as a successful intimidation.
    """

    actor: NPCCard
    target: NPCCard
    new_value: str
    kind: OutcomeKind
    location_id: UUID | None = None


def _format_combat_event(event: CombatEvent) -> str:
    """Render the LOCAL memory text describing the clash *and its resolution*.

    The clause carries who won, the severity (lethal vs non-lethal for
    physical, intimidation submission for mood), and the new state — so
    co-located witnesses can later recall how the fight ended, not just
    that one started. The trailing ``; X is now Y.`` keeps the new
    state explicit alongside the narrative phrasing.
    """
    clause_template = _RESOLUTION_CLAUSE[(event.kind, event.new_value)]
    clause = clause_template.format(target=event.target.name)
    return "{0} {1}; {2} is now {3}.".format(event.actor.name, clause, event.target.name, event.new_value)


def _slots_for_combat(event: CombatEvent) -> slots_mod.MemorySlots:
    """Derive structured slots from a combat event.

    Subject is the attacker, object the target, action the verb tied to
    the outcome (``killed``/``attacked``/``intimidated``), and outcome
    the resolved target state (``dead``/``wounded``/``frightened``).
    """
    return slots_mod.MemorySlots(
        subject=event.actor.name,
        object=event.target.name,
        action=_ACTION_BY_KIND.get((event.kind, event.new_value)),
        outcome=event.new_value,
    )


async def persist_combat_memory(
    memory_manager: MemoryManager,
    event: CombatEvent,
    game_state: GameState,
) -> None:
    """Write a LOCAL knowledge-graph node so witnesses recall the clash."""
    location_id = event.location_id
    if location_id is None:
        scene = game_state.current_scene
        location_id = scene.location_id if scene else None
    description = _format_combat_event(event)
    witness_ids = npc_common.co_located_witness_ids(event.actor, event.target, game_state, location_id)
    await memory_manager.create_memory_from_event(
        MemoryEvent(
            event_description=description,
            witness_ids=witness_ids,
            scope=node_mod.KnowledgeScope.LOCAL,
            location_id=location_id,
            game_time=game_state.game_clock,
            salience=salience_presets.COMBAT,
            valence=charge_presets.COMBAT.base_valence,
            charge_intensity=charge_presets.COMBAT.base_intensity,
            charge_category=charge_presets.COMBAT.category,
            subject_id=event.actor.uuid,
            slots=_slots_for_combat(event),
        ),
    )
    scene_log.append_event(
        game_state,
        scene_log.WitnessedEvent(
            event_type="COMBAT_WITNESS",
            description=description,
            witness_ids=witness_ids,
            target_uuid=event.target.uuid,
            already_persisted=True,
        ),
    )


async def apply_contest_aftermath(
    combatants: tuple[NPCCard, NPCCard],
    contest_roll: ContestRoll | None,
    game_state: GameState,
    memory_manager: MemoryManager | None,
    location_id: UUID | None = None,
) -> None:
    """Predict the dice outcome, persist the combat memory, then commit it.

    Shared by the on-scene aftermath (:mod:`cast.npc_goal_resolution`) and
    the off-scene KILL resolver (:mod:`cast.npc_background_tick`). Order is
    atomic: the memory record is persisted *before* the target's state
    mutates, so a memory-write failure leaves the target untouched (no dead
    body without a memory of the kill). ``location_id=None`` falls back to
    the current scene's location (see :class:`CombatEvent`).
    """
    predicted = predict_contest_outcome(contest_roll)
    if predicted is None:
        return
    actor, target = combatants
    if memory_manager is not None:
        event = CombatEvent(
            actor=actor,
            target=target,
            new_value=predicted.new_value,
            kind=predicted.kind,
            location_id=location_id,
        )
        await persist_combat_memory(memory_manager, event, game_state)
    commit_outcome(actor, target, predicted, game_state.turn_count)
