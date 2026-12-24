"""Bridges between LLM-drafted or completed timeline events and the memories they leave."""

from __future__ import annotations

from cast.schemas.chronicler_response import ScheduledEventDraft
from knowledge import salience as salience_presets
from knowledge.memory_slots import MemoryEvent, MemorySlots
from knowledge.node import KnowledgeScope
from models.game_state import GameState
from timeline.event import EventEffect, GameEvent
from timeline.event_manager import EventManager

_SCOPES_BY_LABEL = {scope.name.lower(): scope for scope in KnowledgeScope}


def schedule_drafts(event_manager: EventManager, drafts: list[ScheduledEventDraft], now: float) -> None:
    """Schedule each draft as a :class:`GameEvent` firing ``draft.hours_from_now`` after ``now``."""
    for draft in drafts:
        event_manager.schedule(
            GameEvent(
                name=draft.name,
                scheduled_at=now,
                duration=draft.hours_from_now,
                location_id=draft.location_id,
                scope=draft.scope,
                on_complete_description=draft.on_complete_description,
                effects=[
                    EventEffect(
                        effect_type=effect.effect_type,
                        target_id=str(effect.target_id),
                        effect_data={
                            "actor_id": str(effect.actor_id),
                            "target_id": str(effect.target_id),
                            "kind": effect.kind,
                        },
                    )
                    for effect in draft.effects
                ],
            )
        )


def build_memory_event(event: GameEvent, game_state: GameState) -> MemoryEvent:
    """Wrap a completed remote :class:`GameEvent` as a memory held by everyone who was at its location.

    There is no slot subject: the clock fired the event, no actor drove it. An unknown scope label is LOCAL.
    """
    location = game_state.locations.get(event.location_id) if event.location_id else None
    description = event.on_complete_description
    return MemoryEvent(
        event_description=description or event.name,
        witness_ids=list(location.npcs_present) if location else [],
        scope=_SCOPES_BY_LABEL.get(event.scope, KnowledgeScope.LOCAL),
        location_id=event.location_id,
        game_time=game_state.game_clock,
        salience=salience_presets.REMOTE_EVENT,
        slots=MemorySlots(
            action=event.name or None,
            outcome=description if description and description != event.name else None,
        ),
    )
