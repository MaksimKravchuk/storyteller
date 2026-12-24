"""Action routing for Director: tool definitions, the routing call, and clarification state.

One :class:`llm.tools.Tool` per action verb (plus ``clarify``) is built from
the Pydantic models in :mod:`cast.schemas.action_plan`, so a verb's tool
schema and its runtime consumer cannot drift. :class:`ActionRouter` runs the
call and persists pending clarifications across turns.
"""

from __future__ import annotations

import json as _json
import types
from collections.abc import Awaitable, Callable
from typing import Any

from loguru import logger

from cast.scene import wait_detection
from cast.schemas import action_plan as plan_schemas
from llm.message import Message, Role, Tool, ToolCall
from models.game_state import GameState

CLARIFY_TOOL_NAME = "clarify"

_VerbPlan = (
    plan_schemas.MovePlan
    | plan_schemas.TalkPlan
    | plan_schemas.ExaminePlan
    | plan_schemas.InteractPlan
    | plan_schemas.SleepPlan
    | plan_schemas.WaitPlan
    | plan_schemas.ExplorePlan
    | plan_schemas.OtherPlan
)
# Result of :func:`parse_tool_call`: one of the eight verb plans or a clarification.
RouteResult = _VerbPlan | plan_schemas.ClarificationRequest

# Lowercase verb-tool name → (plan class, tool description). The LLM sees the
# lowercase name; the class's ``action_type`` literal is the uppercase enum
# downstream consumers read.
_VerbSpec = tuple[type[_VerbPlan], str]
_VERBS: types.MappingProxyType[str, _VerbSpec] = types.MappingProxyType(
    {
        "move": (plan_schemas.MovePlan, "Player moves to a new location or toward a target."),
        "talk": (plan_schemas.TalkPlan, "Player addresses one or more NPCs."),
        "examine": (plan_schemas.ExaminePlan, "Player looks closely at an object, item, or NPC feature."),
        "interact": (plan_schemas.InteractPlan, "Player physically interacts with an object or NPC."),
        "sleep": (plan_schemas.SleepPlan, "Player sleeps, ending the scene."),
        "wait": (plan_schemas.WaitPlan, "Player passes the turn without acting."),
        "explore": (plan_schemas.ExplorePlan, "Player looks around or surveys the surroundings (no move)."),
        "other": (plan_schemas.OtherPlan, "Player action does not fit any other verb."),
    },
)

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
        parameters_schema=plan_schemas.ClarificationRequest.model_json_schema(),
    ),
)


class UnknownToolError(ValueError):
    """Raised when the LLM calls a tool name outside the routing set."""


def forced_wait_plan(player_status: str, input_data: str, language: str) -> plan_schemas.WaitPlan | None:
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
        return plan_schemas.ClarificationRequest.model_validate(call.arguments)
    verb = _VERBS.get(call.name)
    if verb is None:
        raise UnknownToolError(f"Unknown routing tool: {call.name!r}")
    return verb[0].model_validate(call.arguments)


_KEY_PLAYER_ACTION = "player_action"
_KEY_ACTION_TYPE = "action_type"
_DEFAULT_ACTION = "OTHER"


def _role_from_str(role_str: str) -> Role:
    """Map a serialised role string to a Role enum value."""
    return Role.USER if role_str == "user" else Role.ASSISTANT


def _msg_from_dict(msg: dict[str, Any]) -> Message:
    """Build a Message from a serialised dict."""
    return Message(role=_role_from_str(msg["role"]), body=msg["content"])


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
        history = self.load_pending_clarification()
        conversation: list[Message] | None = self.build_scene_history()
        if history:
            message, conversation = player_action, (conversation or []) + history
        else:
            message = self._action_routing_template.format(player_action=player_action)
        call = await self._send_tool(message, tools=list(ACTION_TOOLS), conversation=conversation)
        logger.info("Director route | tool={}", call.name)
        return parse_tool_call(call)

    def save_pending_clarification(
        self,
        player_action: str,
        request: plan_schemas.ClarificationRequest,
    ) -> None:
        """Persist a clarification exchange in game state (JSON-encoded, so saved sessions keep loading)."""
        prompt = self._action_routing_template.format(player_action=player_action)
        self._gs.pending_clarification = [
            {"role": "user", "content": prompt},
            {
                "role": "assistant",
                "content": _json.dumps(request.model_dump(), ensure_ascii=False),
            },
        ]

    def load_pending_clarification(self) -> list[Message] | None:
        """Restore pending clarification from game state as Message objects."""
        raw = self._gs.pending_clarification
        if not raw:
            return None
        return [_msg_from_dict(msg) for msg in raw]

    def build_scene_history(self) -> list[Message] | None:
        """Build user/assistant ``Message`` pairs for the last 10 scene exchanges.

        Assistant turns keep the legacy ``{"action_type", "result_summary"}`` JSON shape.
        """
        log = self._gs.scene_conversation_log
        if not log:
            return None
        messages: list[Message] = []
        for entry in log[-10:]:
            messages.append(
                Message(
                    role=Role.USER,
                    body=f'Player action: "{entry[_KEY_PLAYER_ACTION]}"',
                )
            )
            messages.append(
                Message(
                    role=Role.ASSISTANT,
                    body=_json.dumps(
                        {
                            _KEY_ACTION_TYPE: entry.get(_KEY_ACTION_TYPE, _DEFAULT_ACTION),
                            "result_summary": entry.get("response_summary", ""),
                        },
                        ensure_ascii=False,
                    ),
                )
            )
        return messages if messages else None
