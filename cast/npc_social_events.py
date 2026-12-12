"""Social consequences between NPCs: relationship write-back, memory, and scheduled effects.

* :func:`apply_social_consequence` shifts the wronged (or helped) NPC's
  relationship and may seed a follow-on grudge/debt goal. Shared by the
  scheduled ``SOCIAL_MEMORY`` effect path and by autonomous contest
  outcomes (:mod:`cast.npc_combat`), so an NPC wronged away from the player
  forms the same grudge either way.
* :func:`persist_social_memory_and_goal` writes the social memory node
  for co-located witnesses, then applies the consequence.
* :func:`process_social_effects` / :func:`process_remote_event_memories`
  adapt completed scheduled events onto that path.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable, Iterator
from dataclasses import dataclass
from types import MappingProxyType
from uuid import UUID

from cast import emotional_memory, npc_common
from knowledge import (
    charge as charge_presets,
    memory as memory_mod,
    memory_slots as slots_mod,
    node as node_mod,
    salience as salience_presets,
)
from models.game_state import GameState
from models.goal import Goal, GoalKind, GoalScope, GoalStatus
from models.npc_card import NPCCard
from timeline import effect_memory, event as event_mod

EVENT_HARM = "harm"
EVENT_KINDNESS = "kindness"


@dataclass(frozen=True)
class _KindSpec:
    """Everything one social event kind decides: goal seed, relationship shift, memory wording."""

    goal_candidates: tuple[str, ...]
    intensity_delta: int
    goal_description: str
    action: str
    outcome: str
    salience: float
    charge: charge_presets.ChargePreset


# Harm lands exactly on the ENEMY band (-2) that opens the npc_opportunity
# retaliation window; kindness mirrors it onto ALLY (+2).
_KIND_SPECS: MappingProxyType[str, _KindSpec] = MappingProxyType(
    {
        EVENT_HARM: _KindSpec(
            goal_candidates=("KILL", "PURSUE"),
            intensity_delta=-2,
            goal_description="Retaliate against {0} for off-screen harm.",
            action="harmed",
            outcome="grudge",
            salience=salience_presets.RETALIATION,
            charge=charge_presets.RETALIATION,
        ),
        EVENT_KINDNESS: _KindSpec(
            goal_candidates=("HELP", "PROTECT"),
            intensity_delta=2,
            goal_description="Repay a debt to {0} after off-screen kindness.",
            action="helped",
            outcome="debt",
            salience=salience_presets.REMOTE_EVENT,
            charge=charge_presets.ROUTINE_DIALOGUE,
        ),
    },
)


def _spawn_follow_on_goal(actor: NPCCard, target: NPCCard, spec: _KindSpec) -> None:
    goal_kind = None
    for candidate in spec.goal_candidates:
        candidate_goal_kind = getattr(GoalKind, candidate, None)
        if isinstance(candidate_goal_kind, GoalKind):
            goal_kind = candidate_goal_kind
            break
    if goal_kind is None:
        return
    current_goal = target.life_goal
    if current_goal is not None and current_goal.status is GoalStatus.ACTIVE:
        return
    target.life_goal = Goal(
        scope=GoalScope.LIFE,
        kind=goal_kind,
        description=spec.goal_description.format(actor.name),
        target_uuid=actor.uuid,
    )


def apply_social_consequence(actor: NPCCard, target: NPCCard, kind: str, turn: int | None = None) -> None:
    """Shift ``target``'s relationship toward ``actor`` and seed a follow-on goal.

    Unknown kinds are ignored. A ``harm`` turns the target hostile and may
    seed a KILL grudge; a ``kindness`` warms it and may seed a HELP debt.
    An already-active life goal is never overwritten.
    """
    spec = _KIND_SPECS.get(kind)
    if spec is None:
        return
    emotional_memory.shift_relationship(target, actor.uuid, spec.intensity_delta, turn=turn)
    _spawn_follow_on_goal(actor, target, spec)


@dataclass(frozen=True)
class SocialMemoryEvent:
    """A non-combat social consequence that happened away from the player."""

    actor: NPCCard
    target: NPCCard
    kind: str
    location_id: UUID | None = None
    source_event_id: UUID | None = None


def _location_id_for(event: SocialMemoryEvent, game_state: GameState) -> UUID | None:
    if event.location_id is not None:
        return event.location_id
    if event.target.location_id is not None:
        return event.target.location_id
    scene = game_state.current_scene
    return scene.location_id if scene else None


def _tags_for(event: SocialMemoryEvent, outcome: str) -> list[str]:
    """Return durable identifiers for downstream social-memory queries."""
    tags = [
        "social_memory",
        f"social_memory:{event.kind}",
        f"social_memory:{outcome}",
        "actor:{0}".format(event.actor.uuid),
        "target:{0}".format(event.target.uuid),
    ]
    if event.source_event_id is not None:
        tags.append("source_event:{0}".format(event.source_event_id))
    return tags


async def persist_social_memory_and_goal(
    memory_manager: memory_mod.MemoryManager,
    event: SocialMemoryEvent,
    game_state: GameState,
) -> None:
    """Write a social memory node and seed a deterministic follow-on goal.

    Unknown social event kinds and missing goal kinds are skipped rather
    than raising: scheduled-event payloads are LLM-produced, while the
    follow-on goal enum is code-owned and may not support every desired
    social stance in older saves.
    """
    spec = _KIND_SPECS.get(event.kind)
    if spec is None:
        return
    location_id = _location_id_for(event, game_state)
    charge = spec.charge
    await memory_manager.create_memory_from_event(
        memory_mod.MemoryEvent(
            event_description="{0} formed a {1} after {2} {3} them off-screen.".format(
                event.target.name,
                spec.outcome,
                event.actor.name,
                spec.action,
            ),
            witness_ids=npc_common.co_located_witness_ids(event.actor, event.target, game_state, location_id),
            scope=node_mod.KnowledgeScope.LOCAL,
            location_id=location_id,
            game_time=game_state.game_clock,
            salience=spec.salience,
            valence=charge.base_valence,
            charge_intensity=charge.base_intensity,
            charge_category=charge.category,
            subject_id=event.actor.uuid,
            tags=_tags_for(event, spec.outcome),
            slots=slots_mod.MemorySlots(
                subject=event.actor.name,
                object=event.target.name,
                action=spec.action,
                outcome=spec.outcome,
            ),
        ),
    )
    apply_social_consequence(event.actor, event.target, event.kind, game_state.turn_count)


_SOCIAL_MEMORY_EFFECT = "SOCIAL_MEMORY"
MemoryEventBuilder = Callable[[event_mod.GameEvent], memory_mod.MemoryEvent]


def _resolve_social_effect(
    effect: event_mod.EventEffect,
    location_id: UUID | None,
    source_event_id: UUID,
    game_state: GameState,
) -> SocialMemoryEvent | None:
    actor_id = effect_memory.coerce_uuid(effect.effect_data.get("actor_id"))
    target_id = effect_memory.coerce_uuid(effect.effect_data.get("target_id", effect.target_id))
    if actor_id is None or target_id is None:
        return None
    actor = game_state.npcs.get(actor_id)
    target = game_state.npcs.get(target_id)
    if actor is None or target is None:
        return None
    return SocialMemoryEvent(
        actor=actor,
        target=target,
        kind=str(effect.effect_data.get("kind", "")),
        location_id=location_id,
        source_event_id=source_event_id,
    )


async def _process_social_effect(
    event_effect: tuple[event_mod.GameEvent, event_mod.EventEffect],
    game_state: GameState,
    memory_manager: memory_mod.MemoryManager,
) -> None:
    source_event, effect = event_effect
    if effect.effect_type.upper() != _SOCIAL_MEMORY_EFFECT:
        return
    social_event = _resolve_social_effect(effect, source_event.location_id, source_event.uuid, game_state)
    if social_event is None:
        return
    await persist_social_memory_and_goal(memory_manager, social_event, game_state)


async def process_social_effects(
    events: list[event_mod.GameEvent],
    game_state: GameState,
    memory_manager: memory_mod.MemoryManager,
) -> None:
    """Persist social memory effects carried by completed remote events, one at a time."""
    pairs = [(ev, effect) for ev in events for effect in ev.effects]
    await npc_common.run_sequential(
        pairs,
        lambda event_effect: _process_social_effect(event_effect, game_state, memory_manager),
    )


def _remote_memory_writes(
    events: list[event_mod.GameEvent],
    memory_manager: memory_mod.MemoryManager,
    build_memory_event: MemoryEventBuilder,
) -> Iterator[Awaitable[object]]:
    return (memory_manager.create_memory_from_event(build_memory_event(ev)) for ev in events)


async def process_remote_event_memories(
    events: list[event_mod.GameEvent],
    game_state: GameState,
    memory_manager: memory_mod.MemoryManager,
    build_memory_event: MemoryEventBuilder,
) -> None:
    """Persist ordinary remote memories and social follow-on effects."""
    await asyncio.gather(*_remote_memory_writes(events, memory_manager, build_memory_event))
    await process_social_effects(events, game_state, memory_manager)
