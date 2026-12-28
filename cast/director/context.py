"""Director system-prompt variables and the per-turn logs that feed them."""

from __future__ import annotations

from cast.scene import log as scene_log
from cast.scene.player_context import format_player_appearance, format_player_inventory
from cast.schemas.turn_outputs import TurnOutputs
from models.game_state import GameState, PlayerState
from models.inventory import visible
from models.npc_card import NPCCard
from models.scene import Scene

_SCENE_SUMMARY_CHARS = 500

# Cap on ``PlayerState.player_event_log``; older entries are trimmed so the Character sidebar stays bounded.
_PLAYER_EVENT_LOG_CAP = 30

# Actions that increment the turn counter.
TURN_COUNTING_ACTIONS: frozenset[str] = frozenset(("EXPLORE", "MOVE", "INTERACT", "TALK", "SLEEP", "WAIT"))


def build_context_vars(game_state: GameState) -> dict[str, str]:
    """Return the Director's system prompt variables for the current game state."""
    scene = game_state.current_scene
    setting = game_state.setting
    pois = [poi.primary_name for poi in scene.points_of_interest] if scene else []
    if scene:
        pois.extend(
            entry.name for entry in visible(game_state.world_state.ground.get(scene.location_id, []), carried=False)
        )
    context_vars = {
        "setting_name": setting.name,
        "time_period": setting.time_period,
        "setting_technologies": ", ".join(setting.technologies) or "unknown",
        "social_structure": setting.social_structure or "unknown",
        "scene_description": scene.description if scene else "No scene set yet",
        "npcs_present": format_npcs_present(scene, game_state),
        "points_of_interest": ", ".join(pois) or "None",
        "game_time": game_state.game_time,
        "game_clock": str(round(game_state.game_clock, 1)),
        "player_appearance": format_player_appearance(game_state.player),
        "player_inventory": format_player_inventory(game_state.player),
    }
    history = format_scene_history(game_state)
    if history:
        context_vars["scene_history_summary"] = history
    return context_vars


def format_npcs_present(scene: Scene | None, game_state: GameState) -> str:
    """List the NPCs on stage, one line each so every NPC carries its own disambiguation context."""
    seated = scene.npcs_present if scene else []
    lines = [_npc_line(game_state.npcs[snpc.uuid]) for snpc in seated if snpc.uuid and snpc.uuid in game_state.npcs]
    return "\n".join(lines) or "None"


def _npc_line(npc: NPCCard) -> str:
    """Format an NPC as ``"- name, occupation (status) — appearance"``.

    Lets the Director resolve "the forum guard" or "guy in the helmet" without clarifying.
    """
    line = f"- {npc.name}"
    if npc.occupation:
        line += f", {npc.occupation}"
    if npc.physical_status and npc.physical_status != "healthy":
        line += f" ({npc.physical_status})"
    if npc.appearance.strip():
        line += f" — {npc.appearance.strip()}"
    return line


def format_scene_history(game_state: GameState) -> str:
    """Bullet the last five scene actions; before anything is in the action log, the last five exchanges."""
    if game_state.scene_action_log:
        appearance = format_player_appearance(game_state.player)
        lines = [
            f"- {scene_log.render_scene_log_entry_body(entry, appearance)}"
            for entry in game_state.scene_action_log[-5:]
        ]
    else:
        lines = [
            f"- Player: {entry['player_action']} -> {entry.get('action_type', '?')}"
            for entry in game_state.scene_conversation_log[-5:]
        ]
    return "\n".join(lines)


def append_player_event_log(player: PlayerState, raw_outputs: TurnOutputs) -> None:
    """Append this turn's narrator-consumed highlights to the capped player event log.

    Reuses the Narrator's strings so the Character sidebar mirrors the prose.
    """
    events = [
        *player.player_event_log,
        *raw_outputs.new_npcs,
        *raw_outputs.completed_events,
        *raw_outputs.object_interactions,
    ]
    player.player_event_log = events[-_PLAYER_EVENT_LOG_CAP:]


def append_turn_logs(game_state: GameState, player_action: str, narrated: str, action_type: str) -> None:
    """Count the turn and append it to the conversation logs."""
    if action_type in TURN_COUNTING_ACTIONS:
        game_state.turn_count += 1
        game_state.round_number += 1
    game_state.conversation_log.append(
        {
            "turn": game_state.turn_count,
            "scene_number": game_state.scene_number,
            "player_action": player_action,
            "response": narrated,
            "game_clock": game_state.game_clock,
            # Per-turn snapshot: transcript rebuild can't reconstruct past scenes' entities.
            "visible_entities": [entity.model_dump() for entity in game_state.last_visible_entities],
        }
    )
    game_state.scene_conversation_log.append(
        {
            "player_action": player_action,
            "response_summary": narrated[:_SCENE_SUMMARY_CHARS],
            "action_type": action_type,
        }
    )
