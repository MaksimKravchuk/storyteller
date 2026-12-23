"""Ambient material for WAIT turns: open threads here, who is on shift, and what is about to happen."""

from __future__ import annotations

from uuid import UUID

from cast.director.stage import Stage, Turn
from cast.npc import common as npc_common
from cast.scene import schedule
from cast.schemas import turn_outputs
from models import world_state as world_state_mod
from timeline import time_costs

_WAIT_EVENT_LOOKAHEAD_HOURS = 4.0


def build_wait_context(stage: Stage, turn: Turn) -> turn_outputs.WaitContext:
    """Collect the living-world motion the Narrator renders on a WAIT turn (after NPC turns and departures)."""
    location_id = stage.game_state.player.location_id
    return turn_outputs.WaitContext(
        active_threads=_active_threads(stage, location_id),
        on_shift_npcs=_on_shift_npcs(stage, location_id),
        imminent_events=_imminent_events(stage, turn, location_id),
        hours_waited=time_costs.BASE_ACTION_COSTS["WAIT"],
    )


def _active_threads(stage: Stage, location_id: UUID | None) -> list[world_state_mod.WorldThread]:
    """Return open world threads whose ``involved_locations`` touch ``location_id``."""
    return [
        thread
        for thread in stage.game_state.world_state.threads
        if thread.status == "open" and location_id in thread.involved_locations
    ]


def _on_shift_npcs(stage: Stage, location_id: UUID | None) -> list[str]:
    """Return player-facing labels for NPCs on shift at ``location_id``; empty for an unknown place."""
    gs = stage.game_state
    if location_id is None or location_id not in gs.locations:
        return []
    present = gs.locations[location_id].npcs_present
    residents = (gs.npcs[uid] for uid in present if uid in gs.npcs)
    return [
        npc.label_for_player(gs, npc.occupation or "resident")
        for npc in residents
        if npc_common.can_act(npc) and schedule.is_on_shift(npc.occupation, gs.game_time)
    ]


def _imminent_events(stage: Stage, turn: Turn, location_id: UUID | None) -> list[str]:
    """Return lines for events completed this turn plus pending local events within the lookahead."""
    lines = [event.on_complete_description or event.name for event in turn.completed_events]
    lookahead = stage.game_state.game_clock + _WAIT_EVENT_LOOKAHEAD_HOURS
    for pending in stage.event_manager.get_pending_events():
        if pending.location_id == location_id and pending.completes_at <= lookahead:
            lines.append(pending.on_complete_description or pending.name)
    return lines
