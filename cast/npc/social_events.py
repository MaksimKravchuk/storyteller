"""Social consequences between NPCs: relationship write-back, memory, and scheduled effects.

Scheduled ``SOCIAL_MEMORY`` effects and autonomous contests share one path, so an
NPC wronged away from the player forms the same grudge either way.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from types import MappingProxyType

from cast.npc.common import co_located_witness_ids
from cast.npc.emotional_memory import shift_relationship
from cast.npc.goals import is_active
from knowledge import charge, salience
from knowledge.memory import MemoryEvent, MemoryManager
from knowledge.memory_slots import MemorySlots
from knowledge.node import KnowledgeScope
from models.game_state import GameState
from models.goal import Goal, GoalKind, GoalScope
from models.npc_card import NPCCard
from timeline.effect_memory import coerce_uuid
from timeline.event import EventEffect, GameEvent

EVENT_HARM = "harm"


@dataclass(frozen=True)
class _KindSpec:
    """Everything one social event kind decides: goal seed, relationship shift, memory wording."""

    goal_kind: GoalKind
    intensity_delta: int
    goal_description: str
    action: str
    outcome: str
    salience: float
    charge: charge.ChargePreset


# Harm lands exactly on the ENEMY band (-2) that opens the opportunity
# retaliation window; kindness mirrors it onto ALLY (+2).
_KIND_SPECS: MappingProxyType[str, _KindSpec] = MappingProxyType(
    {
        EVENT_HARM: _KindSpec(
            goal_kind=GoalKind.KILL,
            intensity_delta=-2,
            goal_description="Retaliate against {} for off-screen harm.",
            action="harmed",
            outcome="grudge",
            salience=salience.RETALIATION,
            charge=charge.RETALIATION,
        ),
        "kindness": _KindSpec(
            goal_kind=GoalKind.HELP,
            intensity_delta=2,
            goal_description="Repay a debt to {} after off-screen kindness.",
            action="helped",
            outcome="debt",
            salience=salience.REMOTE_EVENT,
            charge=charge.ROUTINE_DIALOGUE,
        ),
    },
)


def apply_social_consequence(actor: NPCCard, target: NPCCard, kind: str, turn: int | None = None) -> None:
    """Shift ``target``'s relationship toward ``actor`` and seed a follow-on goal (never overwriting an active one)."""
    spec = _KIND_SPECS[kind]
    shift_relationship(target, actor.uuid, spec.intensity_delta, turn=turn)
    if is_active(target.life_goal):
        return
    target.life_goal = Goal(
        scope=GoalScope.LIFE,
        kind=spec.goal_kind,
        description=spec.goal_description.format(actor.name),
        target_uuid=actor.uuid,
    )


def process_social_effects(events: list[GameEvent], game_state: GameState, memory_manager: MemoryManager) -> None:
    """Persist the social memory effects carried by completed events, one at a time."""
    for event in events:
        for effect in event.effects:
            if effect.effect_type.upper() == "SOCIAL_MEMORY":
                _process_social_effect(event, effect, game_state, memory_manager)


def _process_social_effect(
    event: GameEvent,
    effect: EventEffect,
    game_state: GameState,
    memory_manager: MemoryManager,
) -> None:
    """Write one social memory node and its consequence; unknown NPCs and (LLM-produced) kinds are skipped."""
    actor_id = coerce_uuid(effect.effect_data.get("actor_id"))
    target_id = coerce_uuid(effect.effect_data.get("target_id", effect.target_id))
    actor = game_state.npcs.get(actor_id) if actor_id else None
    target = game_state.npcs.get(target_id) if target_id else None
    kind = str(effect.effect_data.get("kind", ""))
    spec = _KIND_SPECS.get(kind)
    if actor is None or target is None or spec is None:
        return
    scene = game_state.current_scene
    location_id = event.location_id or target.location_id or (scene.location_id if scene else None)
    memory_manager.create_memory_from_event(
        MemoryEvent(
            event_description=(
                f"{target.name} formed a {spec.outcome} after {actor.name} {spec.action} them off-screen."
            ),
            witness_ids=co_located_witness_ids(actor, target, game_state, location_id),
            scope=KnowledgeScope.LOCAL,
            location_id=location_id,
            game_time=game_state.game_clock,
            salience=spec.salience,
            valence=spec.charge.base_valence,
            charge_intensity=spec.charge.base_intensity,
            charge_category=spec.charge.category,
            subject_id=actor.uuid,
            tags=[
                "social_memory",
                f"social_memory:{kind}",
                f"social_memory:{spec.outcome}",
                f"actor:{actor.uuid}",
                f"target:{target.uuid}",
                f"source_event:{event.uuid}",
            ],
            slots=MemorySlots(subject=actor.name, object=target.name, action=spec.action, outcome=spec.outcome),
        ),
    )
    apply_social_consequence(actor, target, kind, game_state.turn_count)


def process_remote_event_memories(
    events: list[GameEvent],
    game_state: GameState,
    memory_manager: MemoryManager,
    build_memory_event: Callable[[GameEvent], MemoryEvent],
) -> None:
    """Persist ordinary remote memories and social follow-on effects."""
    for event in events:
        memory_manager.create_memory_from_event(build_memory_event(event))
    process_social_effects(events, game_state, memory_manager)
