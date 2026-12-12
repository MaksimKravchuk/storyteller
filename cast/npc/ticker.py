"""Deterministic schedule-driven NPC movement between turns.

Evicts scene NPCs whose occupation schedule marks them absent at the current
``game_time`` (lines land in :attr:`TurnOutputs.npc_departures`), and seats
residents whose shift has just begun (lines land in :attr:`TurnOutputs.new_npcs`).
"""

from __future__ import annotations

from collections.abc import Set as AbstractSet
from typing import Any
from uuid import UUID

from cast.npc.goals import has_active_tactical_goal
from cast.scene.residents import present_residents
from cast.scene.schedule import NPCScheduleSlot, get_schedule_for, is_on_shift
from cast.schemas import turn_outputs
from knowledge.memory_preservation import preserve_departing_npc_memories
from models.game_state import GameState
from models.scene import Scene, SceneNPC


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
        shift_start_since: str | None = None,
    ) -> None:
        """Evict schedule-absent NPCs, then seat residents whose shift began since ``shift_start_since``.

        ``skip_uuids`` shields NPCs generated this turn, so a freshly placed
        bartender isn't evicted before the Narrator ever describes them.
        ``shift_start_since`` is the time of day before the clock advanced; without it nobody arrives.
        """
        scene = self._gs.current_scene
        if scene is None:
            return
        self._evict(scene, raw_outputs, skip_uuids)
        if shift_start_since is not None:
            self._seat_arrivals(scene, raw_outputs, shift_start_since)

    def _evict(
        self,
        scene: Scene,
        raw_outputs: turn_outputs.TurnOutputs,
        skip_uuids: set[UUID] | None,
    ) -> None:
        """Remove schedule-absent NPCs from the scene and append their departure lines."""
        if not scene.npcs_present:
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

    def _seat_arrivals(self, scene: Scene, raw_outputs: turn_outputs.TurnOutputs, since: str) -> None:
        """Seat living residents of the scene's place who were off shift at ``since`` and are on shift now.

        Only a shift change brings someone in: a resident who walked out of the scene stays out.
        """
        seated = {snpc.uuid for snpc in scene.npcs_present}
        for npc in present_residents(self._gs, scene.location_id):
            if npc.uuid in seated or is_on_shift(npc.occupation, since):
                continue
            seat = SceneNPC(role=npc.occupation or npc.name, uuid=npc.uuid)
            scene.npcs_present.append(seat)
            raw_outputs.new_npcs.append(npc.label_for_player(self._gs, npc.occupation))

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
