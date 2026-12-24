"""World Chronicler — advances the living-world sandbox between scenes."""

from __future__ import annotations

from typing import Any

from cast.performers.base import BasePerformer
from cast.schemas.chronicler_response import ChroniclerResponse
from cast.schemas.turn_outputs import TurnOutputs
from models.game_state import GameState
from models.world_state import WorldThread
from prompts.chronicler_prompts import get_chronicler_prompts

_EMPTY_THREADS_PLACEHOLDER = "(no open threads)"
_EMPTY_TURN_PLACEHOLDER = "(nothing notable happened)"
_UNKNOWN_LOCATION_LABEL = "unknown"
_TURN_SUMMARY_LIMIT = 600


def _describe_current_location(game_state: GameState) -> str:
    """Return a short description of the current scene, or a fallback label."""
    scene = game_state.current_scene
    if scene is None:
        return _UNKNOWN_LOCATION_LABEL
    return scene.description


def _format_threads(threads: list[WorldThread]) -> str:
    """Render open threads as numbered bullets for the prompt."""
    open_threads = [thread for thread in threads if thread.status == "open"]
    if not open_threads:
        return _EMPTY_THREADS_PLACEHOLDER
    lines = [
        f"{idx + 1}. [{thread.category}] {thread.description} — uuid={thread.uuid}"
        for idx, thread in enumerate(open_threads)
    ]
    return "\n".join(lines)


def _summarize_turn(turn: TurnOutputs) -> str:
    """Flatten the typed turn into a few-line text dump."""
    lines: list[str] = []
    if turn.scene is not None:
        lines.append(f"Scene built: {turn.scene.description[:_TURN_SUMMARY_LIMIT]}")
    if turn.new_npcs:
        lines.append(f"New NPCs: {', '.join(turn.new_npcs)}")
    lines += [f"Dialogue — {entry.npc_name}: {entry.response}" for entry in turn.dialogue]
    lines += [f"Item examined: {item}" for item in turn.item_examination]
    lines += [f"NPC {entry.npc_name}: {entry.action}" for entry in turn.npc_turns]
    lines += [f"NPC departs: {departure}" for departure in turn.npc_departures]
    lines += [f"Event resolved: {event}" for event in turn.completed_events]
    if turn.wait:
        lines.append(f"Player waited ({turn.wait_reason or 'voluntary'})")
    return "\n".join(lines) or _EMPTY_TURN_PLACEHOLDER


class WorldChronicler(BasePerformer):
    """Advances world threads, schedules offscreen events, and sets world_mood."""

    def __init__(self, *, llm_client: Any, language: str = "English"):
        prompts = get_chronicler_prompts(language)
        super().__init__(
            llm_client=llm_client,
            system_prompt_template=prompts.system,
        )
        self._advance_template = prompts.advance
        self.set_context(language=language)

    async def act(self, input_data: TurnOutputs, context: dict[str, Any]) -> ChroniclerResponse:
        """Produce a conservative set of world updates from this turn's outputs.

        ``context`` must contain ``game_state``. Failures propagate; the caller treats them as silence.
        """
        game_state: GameState = context["game_state"]
        current_location = _describe_current_location(game_state)

        self.set_context(
            setting_name=game_state.setting.name,
            time_period=game_state.setting.time_period,
            current_location=current_location,
        )

        prompt = self._advance_template.format(
            scene_number=str(game_state.scene_number),
            open_threads=_format_threads(game_state.world_state.threads),
            turn_summary=_summarize_turn(input_data),
        )
        return await self._send_json(prompt, response_model=ChroniclerResponse)
