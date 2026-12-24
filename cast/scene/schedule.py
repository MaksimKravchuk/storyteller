"""Occupation schedules: which time-of-day slots an NPC is at their post."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType


@dataclass(frozen=True)
class NPCScheduleSlot:
    """One time-of-day slot; when absent, ``activity`` is the Narrator's departure line."""

    present: bool
    activity: str = ""


# Keys match ``game_state.game_time``.
DailySchedule = Mapping[str, NPCScheduleSlot]


def _schedule(**absent: str) -> DailySchedule:
    """Build a read-only schedule: present all day except the ``time_of_day=activity`` slots given."""
    return MappingProxyType(
        {
            time: NPCScheduleSlot(present=time not in absent, activity=absent.get(time, ""))
            for time in ("morning", "afternoon", "evening", "night")
        }
    )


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

_DEFAULT_SCHEDULES: MappingProxyType[str, DailySchedule] = MappingProxyType(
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
