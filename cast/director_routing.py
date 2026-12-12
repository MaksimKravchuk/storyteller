"""Action routing for Director: tool definitions, the routing call, and clarification state.

Builds one :class:`llm.tools.Tool` per action verb (plus a ``clarify``
tool) from the Pydantic models in :mod:`cast.schemas.action_plan`. The
LLM picks exactly one; :func:`parse_tool_call` dispatches the returned
:class:`llm.tools.ToolCall` back into the typed :data:`RouteResult`.
Keeping tool schemas single-source with their Pydantic models means an
argument rename on a verb reaches the tool schema and the runtime
consumer at the same time.

:class:`ActionRouter` wraps the invocation, persists the
pending-clarification exchange across turns, and exposes the scene
history so the model has context on previous plans.
"""

from __future__ import annotations

import json as _json
import types
from typing import Awaitable, Callable, Union

from loguru import logger

from cast.schemas import action_plan as plan_schemas
from llm.message import Message, Role, Tool, ToolCall
from models.game_state import GameState

CLARIFY_TOOL_NAME = "clarify"

_VerbPlan = Union[
    plan_schemas.MovePlan,
    plan_schemas.TalkPlan,
    plan_schemas.ExaminePlan,
    plan_schemas.InteractPlan,
    plan_schemas.SleepPlan,
    plan_schemas.WaitPlan,
    plan_schemas.ExplorePlan,
    plan_schemas.OtherPlan,
]
# Result of :func:`parse_tool_call`: one of the eight verb plans or a clarification.
RouteResult = Union[_VerbPlan, plan_schemas.ClarificationRequest]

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


def parse_tool_call(call: ToolCall) -> RouteResult:
    """Validate and build the typed plan for a tool call returned by the LLM.

    Raises :class:`UnknownToolError` if the name is outside the registered
    set and :class:`pydantic.ValidationError` if the arguments do not
    match the verb schema. Provider-level strict tool schemas make
    validation errors rare in production; re-validating here guards
    hand-built ``ToolCall`` instances (e.g. in tests).
    """
    if call.name == CLARIFY_TOOL_NAME:
        return plan_schemas.ClarificationRequest.model_validate(call.arguments)
    verb = _VERBS.get(call.name)
    if verb is None:
        raise UnknownToolError("Unknown routing tool: {0!r}".format(call.name))
    return verb[0].model_validate(call.arguments)


_KEY_PLAYER_ACTION = "player_action"
_KEY_ACTION_TYPE = "action_type"
_DEFAULT_ACTION = "OTHER"


def _role_from_str(role_str: str) -> Role:
    """Map a serialised role string to a Role enum value."""
    return Role.USER if role_str == "user" else Role.ASSISTANT


def _msg_from_dict(msg: dict) -> Message:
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
        """Use the LLM to classify the action and return a typed plan.

        Invokes the provider's tool-call surface via ``_send_tool`` with
        the eight verb tools plus the clarify tool registered in
        :data:`ACTION_TOOLS`. The provider enforces
        the enum at the schema level, so misspellings and off-spec
        values can no longer leak through. Returns one of the eight
        verb plan classes on a routing call, or
        :class:`ClarificationRequest` when the model needs more info.
        """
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
        """Persist a clarification exchange in game state.

        The persisted shape is a JSON-encoded dict so existing saved
        sessions keep deserialising cleanly.
        """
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
        """Build a conversation history from the current scene's log.

        Returns ``Message`` pairs (user action + assistant routing response)
        for the last 10 exchanges. The assistant messages are rendered
        in the legacy ``{"action_type", "result_summary"}`` JSON shape
        so the model sees the same conversational context the pre-tools
        pipeline produced.
        """
        log = self._gs.scene_conversation_log
        if not log:
            return None
        messages: list[Message] = []
        for entry in log[-10:]:
            messages.append(
                Message(
                    role=Role.USER,
                    body='Player action: "{0}"'.format(entry[_KEY_PLAYER_ACTION]),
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
