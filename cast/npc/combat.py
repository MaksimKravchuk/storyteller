"""Contest outcomes: dice, not the LLM, decide hurt/killed/unmoved.

Every contest is rolled by :func:`cast.npc.common.roll_skill_contest`;
:func:`apply_contest_aftermath` predicts, persists the witness memory, then commits — the only safe order.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from types import MappingProxyType
from uuid import UUID

from cast.npc.common import STATUS_DEAD, co_located_witness_ids
from cast.npc.dice import ContestOutcome, ContestRoll, ContestType
from cast.npc.social_events import EVENT_HARM, apply_social_consequence
from cast.scene import log as scene_log
from knowledge import charge, salience
from knowledge.memory import MemoryEvent, MemoryManager
from knowledge.memory_slots import MemorySlots
from knowledge.node import KnowledgeScope
from models.game_state import GameState
from models.npc_card import NPCCard

_STATUS_WOUNDED = "wounded"
_MOOD_FRIGHTENED = "frightened"


class OutcomeKind(StrEnum):
    """Which target field the predicted outcome mutates."""

    PHYSICAL = "physical"
    MOOD = "mood"


@dataclass(frozen=True)
class PredictedOutcome:
    """Pure-function prediction of how a contest changes its target."""

    new_value: str
    kind: OutcomeKind


# (contest type, dice outcome) → the state the target ends up in; other pairs leave it untouched.
_PREDICTED_OUTCOMES: MappingProxyType[tuple[ContestType, ContestOutcome], PredictedOutcome] = MappingProxyType(
    {
        (ContestType.COMBAT, ContestOutcome.ACTOR_DOMINATES): PredictedOutcome(STATUS_DEAD, OutcomeKind.PHYSICAL),
        (ContestType.COMBAT, ContestOutcome.ACTOR_SUCCEEDS): PredictedOutcome(_STATUS_WOUNDED, OutcomeKind.PHYSICAL),
        (ContestType.INTIMIDATION, ContestOutcome.ACTOR_DOMINATES): PredictedOutcome(
            _MOOD_FRIGHTENED, OutcomeKind.MOOD
        ),
    },
)


def predict_contest_outcome(contest_roll: ContestRoll | None) -> PredictedOutcome | None:
    """Return the state change the dice dictate, or ``None`` when there is none."""
    if contest_roll is None:
        return None
    return _PREDICTED_OUTCOMES.get((contest_roll.contest_type, contest_roll.outcome))


def commit_outcome(actor: NPCCard, target: NPCCard, predicted: PredictedOutcome, turn: int | None = None) -> None:
    """Apply a predicted outcome to the target and, if it survives, its grudge against ``actor``."""
    if predicted.kind is OutcomeKind.PHYSICAL:
        target.physical_status = predicted.new_value
    else:
        target.current_mood = predicted.new_value
    if predicted.new_value != STATUS_DEAD:
        apply_social_consequence(actor, target, EVENT_HARM, turn)


# (kind, new state) → (memory resolution clause, memory-slot action verb).
_RESOLUTION: MappingProxyType[tuple[OutcomeKind, str], tuple[str, str]] = MappingProxyType(
    {
        (OutcomeKind.PHYSICAL, STATUS_DEAD): ("attacked and killed {target} with a lethal blow", "killed"),
        (OutcomeKind.PHYSICAL, _STATUS_WOUNDED): ("attacked and wounded {target} in a non-lethal hit", "attacked"),
        (OutcomeKind.MOOD, _MOOD_FRIGHTENED): ("intimidated {target} into submission", "intimidated"),
    },
)


@dataclass(frozen=True)
class CombatEvent:
    """Inputs for :func:`persist_combat_memory`; ``location_id=None`` means the current scene's location."""

    actor: NPCCard
    target: NPCCard
    new_value: str
    kind: OutcomeKind
    location_id: UUID | None = None


def persist_combat_memory(
    memory_manager: MemoryManager,
    event: CombatEvent,
    game_state: GameState,
) -> None:
    """Write a LOCAL knowledge-graph node so witnesses recall the clash."""
    location_id = event.location_id
    if location_id is None:
        scene = game_state.current_scene
        location_id = scene.location_id if scene else None
    clause, verb = _RESOLUTION[(event.kind, event.new_value)]
    actor_name, target_name = event.actor.name, event.target.name
    description = f"{actor_name} {clause.format(target=target_name)}; {target_name} is now {event.new_value}."
    witness_ids = co_located_witness_ids(event.actor, event.target, game_state, location_id)
    memory_manager.create_memory_from_event(
        MemoryEvent(
            event_description=description,
            witness_ids=witness_ids,
            scope=KnowledgeScope.LOCAL,
            location_id=location_id,
            game_time=game_state.game_clock,
            salience=salience.COMBAT,
            valence=charge.COMBAT.base_valence,
            charge_intensity=charge.COMBAT.base_intensity,
            charge_category=charge.COMBAT.category,
            subject_id=event.actor.uuid,
            # Subject attacks object; action is the outcome's verb, outcome the target's new state.
            slots=MemorySlots(subject=actor_name, object=target_name, action=verb, outcome=event.new_value),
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


def apply_contest_aftermath(
    actor: NPCCard,
    target: NPCCard,
    contest_roll: ContestRoll | None,
    game_state: GameState,
    memory_manager: MemoryManager | None,
    location_id: UUID | None = None,
) -> CombatEvent | None:
    """Predict the dice outcome, persist the combat memory, then commit it.

    Memory is written *before* the target mutates, so a write failure leaves no body without a memory.
    """
    predicted = predict_contest_outcome(contest_roll)
    if predicted is None:
        return None
    event = CombatEvent(
        actor=actor,
        target=target,
        new_value=predicted.new_value,
        kind=predicted.kind,
        location_id=location_id,
    )
    if memory_manager is not None:
        persist_combat_memory(memory_manager, event, game_state)
    commit_outcome(actor, target, predicted, game_state.turn_count)
    return event
