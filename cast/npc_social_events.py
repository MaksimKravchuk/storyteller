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

_GOAL_CANDIDATES: MappingProxyType[str, tuple[str, ...]] = MappingProxyType(
    {
        EVENT_HARM: ("KILL", "PURSUE"),
        EVENT_KINDNESS: ("HELP", "PROTECT"),
    },
)
# Harm lands exactly on the ENEMY band (-2) that opens the npc_opportunity
# retaliation window; kindness mirrors it onto ALLY (+2).
_INTENSITY_DELTA_BY_KIND: MappingProxyType[str, int] = MappingProxyType(
    {
        EVENT_HARM: -2,
        EVENT_KINDNESS: 2,
    },
)
_GOAL_DESCRIPTION_BY_KIND: MappingProxyType[str, str] = MappingProxyType(
    {
        EVENT_HARM: "Retaliate against {0} for off-screen harm.",
        EVENT_KINDNESS: "Repay a debt to {0} after off-screen kindness.",
    },
)


def _spawn_follow_on_goal(actor: NPCCard, target: NPCCard, kind: str) -> None:
    goal_kind = None
    for candidate in _GOAL_CANDIDATES.get(kind, ()):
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
        description=_GOAL_DESCRIPTION_BY_KIND[kind].format(actor.name),
        target_uuid=actor.uuid,
    )


def apply_social_consequence(actor: NPCCard, target: NPCCard, kind: str, turn: int | None = None) -> None:
    """Shift ``target``'s relationship toward ``actor`` and seed a follow-on goal.

    Unknown kinds are ignored. A ``harm`` turns the target hostile and may
    seed a KILL grudge; a ``kindness`` warms it and may seed a HELP debt.
    An already-active life goal is never overwritten.
    """
    if kind not in _INTENSITY_DELTA_BY_KIND:
        return
    emotional_memory.shift_relationship(target, actor.uuid, _INTENSITY_DELTA_BY_KIND[kind], turn=turn)
    _spawn_follow_on_goal(actor, target, kind)


_ACTION_BY_KIND: MappingProxyType[str, str] = MappingProxyType(
    {
        EVENT_HARM: "harmed",
        EVENT_KINDNESS: "helped",
    },
)
_OUTCOME_BY_KIND: MappingProxyType[str, str] = MappingProxyType(
    {
        EVENT_HARM: "grudge",
        EVENT_KINDNESS: "debt",
    },
)
_SALIENCE_BY_KIND: MappingProxyType[str, float] = MappingProxyType(
    {
        EVENT_HARM: salience_presets.RETALIATION,
        EVENT_KINDNESS: salience_presets.REMOTE_EVENT,
    },
)
_CHARGE_BY_KIND: MappingProxyType[str, charge_presets.ChargePreset] = MappingProxyType(
    {
        EVENT_HARM: charge_presets.RETALIATION,
        EVENT_KINDNESS: charge_presets.ROUTINE_DIALOGUE,
    },
)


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


def _format_event(event: SocialMemoryEvent) -> str:
    outcome = _OUTCOME_BY_KIND[event.kind]
    action = _ACTION_BY_KIND[event.kind]
    return "{0} formed a {1} after {2} {3} them off-screen.".format(
        event.target.name,
        outcome,
        event.actor.name,
        action,
    )


def _tags_for(event: SocialMemoryEvent) -> list[str]:
    """Return durable identifiers for downstream social-memory queries."""
    actor_id = event.actor.uuid
    target_id = event.target.uuid
    outcome = _OUTCOME_BY_KIND[event.kind]
    tags = [
        "social_memory",
        f"social_memory:{event.kind}",
        f"social_memory:{outcome}",
        f"actor:{actor_id}",
        f"target:{target_id}",
    ]
    if event.source_event_id is not None:
        source_event_id = event.source_event_id
        tags.append(f"source_event:{source_event_id}")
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
    if event.kind not in _OUTCOME_BY_KIND:
        return
    location_id = _location_id_for(event, game_state)
    charge = _CHARGE_BY_KIND[event.kind]
    await memory_manager.create_memory_from_event(
        memory_mod.MemoryEvent(
            event_description=_format_event(event),
            witness_ids=npc_common.co_located_witness_ids(event.actor, event.target, game_state, location_id),
            scope=node_mod.KnowledgeScope.LOCAL,
            location_id=location_id,
            game_time=game_state.game_clock,
            salience=_SALIENCE_BY_KIND[event.kind],
            valence=charge.base_valence,
            charge_intensity=charge.base_intensity,
            charge_category=charge.category,
            subject_id=event.actor.uuid,
            tags=_tags_for(event),
            slots=slots_mod.MemorySlots(
                subject=event.actor.name,
                object=event.target.name,
                action=_ACTION_BY_KIND[event.kind],
                outcome=_OUTCOME_BY_KIND[event.kind],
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
