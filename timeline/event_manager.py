"""EventManager — advances game time and resolves scheduled events."""

from __future__ import annotations

from typing import TYPE_CHECKING
from uuid import UUID

from timeline.effect_applier import EffectApplier
from timeline.event import EventStatus, GameEvent

if TYPE_CHECKING:
    from knowledge.graph import KnowledgeGraph
    from models.game_state import GameState


class EventManager:
    """Manages the game timeline: advancing the clock resolves and applies completed events."""

    def __init__(self, game_state: GameState, knowledge_graph: KnowledgeGraph):
        self._game_state = game_state
        self._applier = EffectApplier(game_state, knowledge_graph)
        self._events: list[GameEvent] = []

    @property
    def all_events(self) -> list[GameEvent]:
        """Return a copy of the events list (for persistence)."""
        return list(self._events)

    @all_events.setter
    def all_events(self, events: list[GameEvent]) -> None:
        """Restore events from persistence."""
        self._events = list(events)

    def schedule(self, event: GameEvent) -> UUID:
        """Add an event to the timeline. Returns the event UUID."""
        self._events.append(event)
        return event.uuid

    def advance_time(self, hours: float) -> list[GameEvent]:
        """Advance the clock by ``hours``; return the events completed in this step, earliest first."""
        clock_before = self._game_state.game_clock
        self._game_state.advance_clock(hours)
        clock_after = self._game_state.game_clock
        completed = [ev for ev in self.get_pending_events() if clock_before < ev.completes_at <= clock_after]
        completed.sort(key=lambda event: event.completes_at)
        for event in completed:
            event.status = EventStatus.COMPLETED
        for event in completed:
            for effect in event.effects:
                self._applier.apply(effect)
        return completed

    def get_pending_events(self) -> list[GameEvent]:
        """Return all pending events."""
        return [ev for ev in self._events if ev.status == EventStatus.PENDING]
