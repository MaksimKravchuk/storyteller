"""Deterministic schedule-driven NPC movement between turns.

The :class:`NPCTicker` is the non-LLM counterpart to
:class:`cast.npc_turn.NPCTurnResolver`. It runs once per turn after
the LLM-driven NPC turns have been resolved and before the World
Chronicler is consulted. Its only job is to walk the NPCs currently
in the player's scene, match each against a default daily schedule
keyed off their ``occupation``, and evict any NPC whose schedule
says they are *not* present at the current ``game_state.game_time``.

Evicted NPCs show up in :attr:`TurnOutputs.npc_departures`, which the
:class:`cast.narrator.Narrator` renders as ``Someone departs: ...``
lines in the final prose.

Callers can pass ``skip_uuids`` to :meth:`NPCTicker.tick` to shield a
set of NPCs from eviction for a single turn. :class:`PlanExecutor`
uses this to exclude NPCs that were *generated* this very turn —
without it, a bartender placed in a morning tavern by the Scene
Builder would be evicted before the Narrator ever describes them as
present, producing ``Someone departs: Marco is still asleep...`` for
a character the player has never met.

No LLM calls, no schema, no persistence: every decision is a pure
function of ``game_state.game_time`` + each NPC's ``occupation``.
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
    """One time-of-day slot in an NPC's daily schedule.

    When ``present`` is True the NPC stays in whichever scene they are
    already in and ``activity`` is ignored. When ``present`` is False
    the ticker evicts them and uses ``activity`` as the human-readable
    departure line for the Narrator (e.g. ``"heads off to the
    barracks for the night watch"``).
    """

    present: bool
    activity: str = ""


# A full daily schedule: one slot per time-of-day label used by
# :meth:`GameState.advance_clock`. Keys match ``game_state.game_time``.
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
    """Return the default daily schedule for an NPC ``occupation``.

    Unknown or empty occupations fall back to the always-present
    schedule, which means the ticker becomes a no-op for that NPC.
    Matching is case-insensitive on a stripped occupation string.
    """
    key = (occupation or "").strip().lower()
    return _DEFAULT_SCHEDULES.get(key, _ALWAYS_PRESENT)


def is_on_shift(occupation: str | None, time_of_day: str) -> bool:
    """Return False only when the occupation's schedule marks the NPC absent at ``time_of_day``."""
    slot = get_schedule_for(occupation).get(time_of_day)
    return slot is None or slot.present


def _departure_line(npc: Any, slot: NPCScheduleSlot, game_state: GameState) -> str:
    """Render a departure line that reads naturally under ``Someone departs:``.

    The label is gated on ``player.known_npcs`` via
    :meth:`NPCCard.label_for_player` — the same gate the on-shift and
    scene ``people visible`` producers already use — so an NPC the
    player has not met departs as their ``short_descriptor`` (or
    ``occupation`` fallback), never their proper name. An introduced
    NPC keeps the ``"Name (Occupation)"`` shape.
    """
    label = npc.label_for_player(game_state, npc.occupation or "resident")
    activity = slot.activity or "steps away"
    return "{0} {1}".format(label, activity)


class NPCTicker:
    """Deterministic NPC departure resolver.

    Holds a reference to the live :class:`GameState`; callers invoke
    :meth:`tick` once per turn from
    :class:`cast.director_execution.PlanExecutor`.
    """

    def __init__(self, game_state: GameState) -> None:
        self._gs = game_state

    def tick(
        self,
        raw_outputs: turn_outputs.TurnOutputs,
        skip_uuids: set[UUID] | None = None,
    ) -> None:
        """Evict schedule-absent NPCs from the current scene.

        ``skip_uuids`` is an optional set of NPC UUIDs to shield from
        eviction for this tick only. :class:`PlanExecutor` populates
        it with NPCs that were *generated this very turn* so that a
        freshly-placed bartender in a morning tavern is not evicted
        before the Narrator ever describes them as present.

        Mutations (all in place):

        * ``game_state.current_scene.npcs_present`` — filtered down
          to the NPCs that remain present at the current time of day.
        * ``raw_outputs.npc_departures`` — extended with one
          human-readable line per evicted NPC. The list is *appended*
          to rather than replaced, so the ticker composes with any
          other future producer of departure lines without stomping
          on its output.

        This method is a no-op when there is no current scene, when
        the scene has no NPCs, or when every NPC's schedule says
        "present" for the current ``game_time``. It never calls the
        LLM and never raises on missing NPC records — unknown UUIDs
        are silently kept in place so a stale ``SceneNPC`` cannot
        wedge the turn.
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

        # Preserve each departing NPC's session memories as hearsay for
        # the rest of the city BEFORE mutating the scene. Skipping this
        # would silently garbage-collect player-caused events (KER-9)
        # every time an NPC's schedule swings out of the tavern.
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
        """Split scene NPCs into (kept, departure_lines, departing_uuids).

        Uninitialised shells (``uuid=None``) and ``skip_uuids`` (same-turn
        generated NPCs) are always kept. ``departing_uuids`` lets
        :meth:`tick` preserve memories before the scene mutation.
        """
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

        Shells, shielded and unknown UUIDs stay put. Active tactical goals override the schedule:
        a guard who just took a swing at the player isn't going to wander off
        to the barracks because the clock rolled past sundown; the
        :func:`tick_tactical_ttl` sweep later in the turn retires the override.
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
