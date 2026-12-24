"""Action routing for Director: tool definitions, the routing call, and clarification state.

One :class:`llm.tools.Tool` per action verb (plus ``clarify``) is built from
the Pydantic models in :mod:`cast.schemas.action_plan`, so a verb's tool
schema and its runtime consumer cannot drift. :class:`ActionRouter` runs the
call and persists pending clarifications across turns.
"""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable

from loguru import logger

from cast.scene import wait_detection
from cast.schemas.action_plan import (
    ActionPlan,
    ClarificationRequest,
    ExaminePlan,
    ExplorePlan,
    InteractPlan,
    MovePlan,
    OtherPlan,
    SleepPlan,
    TalkPlan,
    WaitPlan,
)
from llm.message import Message, Role, Tool, ToolCall
from models.game_state import GameState

CLARIFY_TOOL_NAME = "clarify"

RouteResult = ActionPlan | ClarificationRequest

# Lowercase tool name the LLM sees → (plan class, tool description).
_VERBS: dict[str, tuple[type[ActionPlan], str]] = {
    "move": (MovePlan, "Player moves to a new location or toward a target."),
    "talk": (TalkPlan, "Player addresses one or more NPCs."),
    "examine": (ExaminePlan, "Player looks closely at an object, item, or NPC feature."),
    "interact": (InteractPlan, "Player physically interacts with an object or NPC."),
    "sleep": (SleepPlan, "Player sleeps, ending the scene."),
    "wait": (WaitPlan, "Player passes the turn without acting."),
    "explore": (ExplorePlan, "Player looks around or surveys the surroundings (no move)."),
    "other": (OtherPlan, "Player action does not fit any other verb."),
}

ACTION_TOOLS: tuple[Tool, ...] = (
    *(
        Tool(name=name, description=description, parameters_schema=model.model_json_schema())
        for name, (model, description) in _VERBS.items()
    ),
    Tool(
        name=CLARIFY_TOOL_NAME,
        description=(
            "Ask the player for clarification when the action target is "
            "genuinely ambiguous. Do NOT use this to confirm intent or "
            "morality — accept the player's stated action as-is."
        ),
        parameters_schema=ClarificationRequest.model_json_schema(),
    ),
)


class UnknownToolError(ValueError):
    """Raised when the LLM calls a tool name outside the routing set."""


def forced_wait_plan(player_status: str, input_data: str, language: str) -> WaitPlan | None:
    """Short-circuit to WAIT if player is incapacitated or typed a wait keyword."""
    if wait_detection.is_incapacitated(player_status):
        return wait_detection.build_forced_wait_plan(player_status)
    if wait_detection.detect_wait_intent(input_data, language):
        return wait_detection.build_forced_wait_plan("voluntary")
    return None


def parse_tool_call(call: ToolCall) -> RouteResult:
    """Validate and build the typed plan for a tool call returned by the LLM.

    Raises :class:`UnknownToolError` for unknown names and
    :class:`pydantic.ValidationError` for bad arguments (guards hand-built ``ToolCall``s).
    """
    if call.name == CLARIFY_TOOL_NAME:
        return ClarificationRequest.model_validate(call.arguments)
    verb = _VERBS.get(call.name)
    if verb is None:
        raise UnknownToolError(f"Unknown routing tool: {call.name!r}")
    return verb[0].model_validate(call.arguments)


class ActionRouter:
    """Handles action classification and clarification flow."""

    def __init__(
        self,
        game_state: GameState,
        send_tool_fn: Callable[..., Awaitable[ToolCall]],
        action_routing_template: str,
    ) -> None:
        self._gs = game_state
        self._send_tool = send_tool_fn
        self._action_routing_template = action_routing_template

    async def route_action(self, player_action: str) -> RouteResult:
        """Classify the action via provider tool calls; return a verb plan or :class:`ClarificationRequest`."""
        conversation = self.build_scene_history()
        pending = self._gs.pending_clarification
        if pending:
            message = player_action
            conversation += [
                Message(role=Role.USER if msg["role"] == "user" else Role.ASSISTANT, body=msg["content"])
                for msg in pending
            ]
        else:
            message = self._action_routing_template.format(player_action=player_action)
        call = await self._send_tool(message, tools=list(ACTION_TOOLS), conversation=conversation or None)
        logger.info("Director route | tool={}", call.name)
        return parse_tool_call(call)

    def save_pending_clarification(self, player_action: str, request: ClarificationRequest) -> None:
        """Persist a clarification exchange in game state (JSON-encoded, so saved sessions keep loading)."""
        self._gs.pending_clarification = [
            {"role": "user", "content": self._action_routing_template.format(player_action=player_action)},
            {"role": "assistant", "content": json.dumps(request.model_dump(), ensure_ascii=False)},
        ]

    def build_scene_history(self) -> list[Message]:
        """Build user/assistant ``Message`` pairs for the last 10 scene exchanges."""
        messages: list[Message] = []
        for entry in self._gs.scene_conversation_log[-10:]:
            result = {
                "action_type": entry.get("action_type", "OTHER"),
                "result_summary": entry.get("response_summary", ""),
            }
            messages += [
                Message(role=Role.USER, body=f'Player action: "{entry["player_action"]}"'),
                Message(role=Role.ASSISTANT, body=json.dumps(result, ensure_ascii=False)),
            ]
        return messages
