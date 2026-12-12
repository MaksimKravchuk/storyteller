"""Deterministic schedule-driven NPC movement between turns.

Evicts scene NPCs whose occupation schedule marks them absent at the current
``game_time``; departures land in :attr:`TurnOutputs.npc_departures`.
"""

from __future__ import annotations

import types
from collections.abc import Mapping
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from typing import Any
from uuid import UUID

from cast.npc_goals import has_active_tactical_goal
from cast.schemas import turn_outputs
from knowledge.memory_preservation import preserve_departing_npc_memories
from models.game_state import GameState

_MORNING = "morning"
_AFTERNOON = "afternoon"
_EVENING = "evening"
_NIGHT = "night"


@dataclass(frozen=True)
class NPCScheduleSlot:
    """One time-of-day slot; when absent, ``activity`` is the Narrator's departure line."""

    present: bool
    activity: str = ""


# Keys match ``game_state.game_time``.
DailySchedule = Mapping[str, NPCScheduleSlot]

_PRESENT = NPCScheduleSlot(present=True)
_TIMES_OF_DAY = (_MORNING, _AFTERNOON, _EVENING, _NIGHT)


def _schedule(**absent: str) -> DailySchedule:
    """Build a read-only schedule: present all day except the ``time_of_day=activity`` slots given."""
    slots = {time: _PRESENT for time in _TIMES_OF_DAY}
    for time, activity in absent.items():
        slots[time] = NPCScheduleSlot(present=False, activity=activity)
    return types.MappingProxyType(slots)


_MARKET_CLOSED = "packs up the stall and walks home for supper"
_BAKER_NIGHT = "heads home to rest before the pre-dawn bake"

_ALWAYS_PRESENT = _schedule()
_TAVERN_SCHEDULE = _schedule(
    morning="is still asleep upstairs after a long night behind the bar",
    afternoon="slips out to the market for supplies before the evening rush",
)
_DAY_SHIFT_SCHEDULE = _schedule(night="heads off to the barracks for the night watch")
_MARKET_SCHEDULE = _schedule(evening=_MARKET_CLOSED, night=_MARKET_CLOSED)
_BAKERY_SCHEDULE = _schedule(
    afternoon="shutters the bakery once the morning bread is gone",
    evening=_BAKER_NIGHT,
    night=_BAKER_NIGHT,
)

_DEFAULT_SCHEDULES: types.MappingProxyType[str, DailySchedule] = types.MappingProxyType(
    {
        "bartender": _TAVERN_SCHEDULE,
        "barmaid": _TAVERN_SCHEDULE,
        "innkeeper": _TAVERN_SCHEDULE,
        "tavern keeper": _TAVERN_SCHEDULE,
        "guard": _DAY_SHIFT_SCHEDULE,
        "watchman": _DAY_SHIFT_SCHEDULE,
        "soldier": _DAY_SHIFT_SCHEDULE,
        "merchant": _MARKET_SCHEDULE,
        "shopkeeper": _MARKET_SCHEDULE,
        "trader": _MARKET_SCHEDULE,
        "farmer": _MARKET_SCHEDULE,
        "baker": _BAKERY_SCHEDULE,
    },
)


def get_schedule_for(occupation: str | None) -> DailySchedule:
    """Return the default daily schedule for ``occupation`` (case-insensitive; unknown = always present)."""
    key = (occupation or "").strip().lower()
    return _DEFAULT_SCHEDULES.get(key, _ALWAYS_PRESENT)


def is_on_shift(occupation: str | None, time_of_day: str) -> bool:
    """Return False only when the occupation's schedule marks the NPC absent at ``time_of_day``."""
    slot = get_schedule_for(occupation).get(time_of_day)
    return slot is None or slot.present


def _departure_line(npc: Any, slot: NPCScheduleSlot, game_state: GameState) -> str:
    """Render a departure line; unmet NPCs are labelled by descriptor, never their proper name."""
    label = npc.label_for_player(game_state, npc.occupation or "resident")
    activity = slot.activity or "steps away"
    return "{0} {1}".format(label, activity)


class NPCTicker:
    """Deterministic NPC departure resolver, ticked once per turn."""

    def __init__(self, game_state: GameState) -> None:
        self._gs = game_state

    def tick(
        self,
        raw_outputs: turn_outputs.TurnOutputs,
        skip_uuids: set[UUID] | None = None,
    ) -> None:
        """Evict schedule-absent NPCs from the scene and append their departure lines.

        ``skip_uuids`` shields NPCs generated this turn, so a freshly placed
        bartender isn't evicted before the Narrator ever describes them.
        """
        scene = self._gs.current_scene
        if scene is None or not scene.npcs_present:
            return

        remaining, departures, departing_uuids = self._partition(
            scene.npcs_present,
            self._gs.game_time,
            skip_uuids or frozenset(),
        )
        if not departures:
            return

        # Preserve departing NPCs' memories as hearsay BEFORE mutating the scene,
        # or player-caused events are lost whenever a schedule swings out.
        for uuid in departing_uuids:
            preserve_departing_npc_memories(
                self._gs.knowledge_graph,
                self._gs,
                uuid,
                scene.location_id,
            )

        scene.npcs_present = remaining
        raw_outputs.npc_departures.extend(departures)

    def _partition(
        self,
        scene_npcs: list[Any],
        time_of_day: str,
        skip_uuids: AbstractSet[UUID],
    ) -> tuple[list[Any], list[str], list[UUID]]:
        """Split scene NPCs into (kept, departure_lines, departing_uuids)."""
        remaining: list[Any] = []
        departures: list[str] = []
        departing_uuids: list[UUID] = []
        for snpc in scene_npcs:
            line = self._departure(snpc.uuid, time_of_day, skip_uuids)
            if line is None:
                remaining.append(snpc)
                continue
            departures.append(line)
            departing_uuids.append(snpc.uuid)
        return remaining, departures, departing_uuids

    def _departure(self, npc_uuid: UUID | None, time_of_day: str, skip_uuids: AbstractSet[UUID]) -> str | None:
        """Return a departure line if this NPC should leave, else None.

        Shells, shielded and unknown UUIDs stay put; an active tactical goal overrides the schedule.
        """
        if npc_uuid is None or npc_uuid in skip_uuids:
            return None
        npc = self._gs.npcs.get(npc_uuid)
        if npc is None or has_active_tactical_goal(npc):
            return None
        slot = get_schedule_for(npc.occupation).get(time_of_day)
        if slot is None or slot.present:
            return None
        return _departure_line(npc, slot, self._gs)
