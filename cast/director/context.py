"""Context formatting helpers for Director."""

from __future__ import annotations

from typing import Any
from uuid import UUID

from cast.scene import log as scene_log_mod
from cast.scene.player_context import format_player_appearance, format_player_inventory
from cast.schemas.turn_outputs import TurnOutputs
from models.game_state import GameState, PlayerState

_SCENE_SUMMARY_CHARS = 500
_UNKNOWN_SETTING_DETAIL = "unknown"

# Cap on ``PlayerState.player_event_log``; older entries are trimmed so the Character sidebar stays bounded.
_PLAYER_EVENT_LOG_CAP = 30

_KEY_PLAYER_ACTION = "player_action"
_KEY_ACTION_TYPE = "action_type"

# Actions that increment the turn counter.
TURN_COUNTING_ACTIONS: frozenset[str] = frozenset(("EXPLORE", "MOVE", "INTERACT", "TALK", "SLEEP", "WAIT"))


def _format_scene_entry(entry: Any, game_state: GameState | None = None) -> str:
    """Format a recent scene-history entry as a bullet point."""
    if game_state is not None:
        body = scene_log_mod.render_scene_log_entry_body(
            entry,
            format_player_appearance(game_state.player),
        )
        return "- {0}".format(body)
    action = entry[_KEY_PLAYER_ACTION]
    action_type = entry.get(_KEY_ACTION_TYPE, "?")
    return f"- Player: {action} -> {action_type}"


def _npc_disambiguation_line(npc: Any) -> str:
    """Format an NPC as ``"- name, occupation (status) — appearance"`` for the prompt.

    Lets the Director resolve "the forum guard" or "guy in the helmet" without clarifying.
    """
    label = npc.name
    if npc.occupation:
        label = "{0}, {1}".format(label, npc.occupation)
    if npc.physical_status and npc.physical_status != "healthy":
        label = "{0} ({1})".format(label, npc.physical_status)
    appearance = npc.appearance.strip()
    if appearance:
        return "- {0} — {1}".format(label, appearance)
    return "- {0}".format(label)


def format_npcs_present(scene: Any, game_state: GameState) -> str:
    """Multi-line so each NPC carries its own disambiguation context."""
    if not scene:
        return "None"
    all_npcs = game_state.npcs
    present = [snpc for snpc in scene.npcs_present if snpc.uuid and snpc.uuid in all_npcs]
    lines = [_npc_disambiguation_line(all_npcs[snpc.uuid]) for snpc in present]
    return "\n".join(lines) or "None"


def format_pois(scene: Any) -> str:
    """Format points of interest for the system prompt."""
    if scene and scene.points_of_interest:
        return ", ".join(poi.primary_name for poi in scene.points_of_interest)
    return "None"


def format_scene_history(game_state: GameState) -> str | None:
    """Format recent scene actions for the system prompt."""
    source_log = game_state.scene_action_log or game_state.scene_conversation_log
    if not source_log:
        return None
    # Action-log entries render through the scene log; legacy conversation entries need no state.
    entry_state = game_state if game_state.scene_action_log else None
    lines = [_format_scene_entry(entry, entry_state) for entry in source_log[-5:]]
    return "\n".join(lines)


def append_player_event_log(player: PlayerState, raw_outputs: TurnOutputs) -> None:
    """Append this turn's narrator-consumed highlights to the capped player event log.

    Reuses the Narrator's strings so the Character sidebar mirrors the prose.
    """
    player.player_event_log.extend(raw_outputs.new_npcs)
    player.player_event_log.extend(raw_outputs.completed_events)
    player.player_event_log.extend(raw_outputs.object_interactions)
    if len(player.player_event_log) > _PLAYER_EVENT_LOG_CAP:
        player.player_event_log = player.player_event_log[-_PLAYER_EVENT_LOG_CAP:]


def get_location_name(location_id: UUID | None, game_state: GameState) -> str:
    """Resolve a location ID to its name."""
    locations = game_state.locations
    if location_id is not None and location_id in locations:
        return locations[location_id].name
    return "this place"


class ContextFormatter:
    """Manages Director system prompt context and turn logs."""

    def __init__(self, game_state: GameState) -> None:
        self._gs = game_state

    def sync_context(self, performer: Any) -> None:
        """Update system prompt variables from the current game state."""
        scene = self._gs.current_scene
        player = self._gs.player
        technologies = self._gs.setting.technologies
        context_vars = dict(
            setting_name=self._gs.setting.name,
            time_period=self._gs.setting.time_period,
            setting_technologies=", ".join(technologies) if technologies else _UNKNOWN_SETTING_DETAIL,
            social_structure=self._gs.setting.social_structure or _UNKNOWN_SETTING_DETAIL,
            scene_description=(scene.description if scene else "No scene set yet"),
            npcs_present=format_npcs_present(scene, self._gs),
            points_of_interest=format_pois(scene),
            game_time=self._gs.game_time,
            game_clock=str(round(self._gs.game_clock, 1)),
            player_appearance=format_player_appearance(player),
            player_inventory=format_player_inventory(player),
        )
        history_summary = format_scene_history(self._gs)
        if history_summary:
            context_vars["scene_history_summary"] = history_summary
        performer.set_context(**context_vars)

    def append_turn_logs(self, player_action: str, narrated_response: str, action_type: str) -> None:
        """Update game state conversation logs after a turn."""
        if action_type in TURN_COUNTING_ACTIONS:
            self._gs.turn_count += 1
            self._gs.round_number += 1
        self._gs.conversation_log.append(
            {
                "turn": self._gs.turn_count,
                "scene_number": self._gs.scene_number,
                _KEY_PLAYER_ACTION: player_action,
                "response": narrated_response,
                "game_clock": self._gs.game_clock,
                # Per-turn snapshot: transcript rebuild can't reconstruct past scenes' entities.
                "visible_entities": [entity.model_dump() for entity in self._gs.last_visible_entities],
            }
        )
        self._gs.scene_conversation_log.append(
            {
                _KEY_PLAYER_ACTION: player_action,
                "response_summary": narrated_response[:_SCENE_SUMMARY_CHARS],
                _KEY_ACTION_TYPE: action_type,
            }
        )
