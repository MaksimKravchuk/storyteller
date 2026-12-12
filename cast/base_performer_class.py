"""Base class for all theater agents (performers)."""

import json
import re
import time
from abc import ABC, abstractmethod
from typing import Any, NamedTuple, TypeVar

from cast import _reliability_metrics
from llm import call_logger, turn_stream
from llm.base_client import BaseLLMClient, LLMJSONError, OutputFormat
from llm.message import LLMResponse, Message, Role, Tool, ToolCall
from loguru import logger
from prompts.base_template import PromptTemplate
from pydantic import BaseModel, ValidationError

_LOG_PREVIEW_CHARS = 200
_VALIDATION_ERROR_PREVIEW_CHARS = 400
_VALIDATION_FEEDBACK_TEMPLATE = (
    "Your JSON was structurally valid but failed schema validation:\n"
    "{0}\n"
    "Return the same response corrected to match the schema, as JSON only."
)

BaseModelT = TypeVar("BaseModelT", bound=BaseModel)

_MARKDOWN_FENCE_RE = re.compile(r"^```[a-zA-Z]*\s*\n?(.*?)\n?```", re.DOTALL)
# Strict structured outputs retry once, and only for malformed JSON.
_STRICT_ATTEMPTS = 2


class _RetryContext(NamedTuple):
    """Parameters shared between the attempts of one ``_send_json`` call."""

    user_message: str
    conversation: list[Message] | None
    retries: int
    response_model: type[BaseModel]
    max_tokens: int | None = None
    attempt: int = 0


def _strip_markdown_fence(text: str) -> str:
    """Strip a markdown code fence from an LLM response, returning bare content."""
    stripped = text.strip()
    match = _MARKDOWN_FENCE_RE.match(stripped)
    return match.group(1).strip() if match else stripped


def _strict_json_error(raw: str, exc: Exception) -> LLMJSONError:
    """Wrap a strict structured-output decode or schema failure as ``LLMJSONError``."""
    return LLMJSONError("Strict structured output failed validation: {0}".format(exc), raw_response=raw)


_TOOL_CALL_LOG_TEMPLATE = "[tool:{0}] {1}"


def _parent_agent(stack: list[str]) -> str | None:
    """Return the agent that called the innermost agent on ``stack``, if any."""
    return stack[-2] if len(stack) >= 2 else None


def _render_response_content(response: LLMResponse) -> str:
    """Render the admin log's ``response_content``: ``[tool:<name>] {args}`` lines, then any body prose."""
    if not response.tool_calls:
        return response.body
    tool_lines = [
        _TOOL_CALL_LOG_TEMPLATE.format(
            call.name,
            json.dumps(call.arguments, ensure_ascii=False, default=str),
        )
        for call in response.tool_calls
    ]
    joined = "\n".join(tool_lines)
    if response.body:
        return "{0}\n{1}".format(joined, response.body)
    return joined


def _record_llm_call(
    agent_name: str,
    model: str,
    response: LLMResponse,
    system_prompt: str,
    messages: list[Message],
) -> None:
    """Log the LLM call and capture details for the admin dashboard."""
    parent = _parent_agent(call_logger.agent_stack.get(None) or [])
    logger.info(
        "LLM | agent={} model={} parent={} | prompt_tokens={} completion_tokens={} duration_ms={}",
        agent_name,
        model,
        parent,
        response.usage.get("prompt_tokens"),
        response.usage.get("completion_tokens"),
        response.usage.get("duration_ms", 0),
    )
    session_id = call_logger.current_session_id.get(None)
    if session_id is None:
        return
    buf = call_logger.call_log_buffer.get(None)
    if buf is None:
        buf = []
        call_logger.call_log_buffer.set(buf)
    # Append in place: tasks spawned by ``asyncio.gather`` share this list through their context copy.
    buf.append(
        {
            "session_id": session_id,
            "agent_name": agent_name,
            "model": model,
            "system_prompt": system_prompt,
            "messages": [{"role": msg.role.value, "content": msg.body} for msg in messages],
            "response_content": _render_response_content(response),
            "prompt_tokens": response.usage.get("prompt_tokens"),
            "completion_tokens": response.usage.get("completion_tokens"),
            "parent_agent": parent,
            "call_sequence": call_logger.next_sequence(),
        }
    )


async def _retry_after_validation_failure(
    performer: "BasePerformer",
    ctx: _RetryContext,
    assistant_text: str,
    exc: ValidationError,
) -> Any:
    """Retry with validation feedback or raise after exhausting attempts.

    Prompt-fallback path only: the strict path's shape is provider-guaranteed,
    so a failure there is a bug, not a recoverable miss.
    """
    errors_preview = str(exc.errors())[:_VALIDATION_ERROR_PREVIEW_CHARS]
    logger.warning(
        "LLM JSON failed schema validation on attempt {}/{}: {}",
        ctx.attempt + 1,
        ctx.retries + 1,
        errors_preview,
    )
    _reliability_metrics.record_retry(type(performer).__name__, ctx.attempt + 1)
    if ctx.attempt >= ctx.retries:
        raise LLMJSONError(
            "Agent failed schema validation after {0} attempts. Errors: {1}".format(
                ctx.retries + 1,
                errors_preview,
            ),
            raw_response=assistant_text,
        )
    retry_conversation = list(ctx.conversation or [])
    retry_conversation.append(Message(role=Role.ASSISTANT, body=assistant_text))
    retry_conversation.append(
        Message(
            role=Role.USER,
            body=_VALIDATION_FEEDBACK_TEMPLATE.format(exc.errors()),
        ),
    )
    return await _send_json_prompt_fallback(
        performer,
        ctx._replace(conversation=retry_conversation, attempt=ctx.attempt + 1),
    )


async def _send_json_prompt_fallback(performer: "BasePerformer", ctx: _RetryContext) -> Any:
    """Prompt-based JSON path: decode failures raise ``LLMJSONError``; validation failures retry with feedback."""
    raw = await performer._send(
        ctx.user_message,
        conversation=ctx.conversation,
        response_format={"type": "json_object"},
        max_tokens=ctx.max_tokens,
    )
    cleaned = _strip_markdown_fence(raw)
    try:
        parsed = json.loads(cleaned)
    except json.JSONDecodeError as exc:
        preview = raw[:_LOG_PREVIEW_CHARS]
        raise LLMJSONError(
            "Agent returned non-JSON response on fallback path: {0}".format(preview),
            raw_response=raw,
        ) from exc

    try:
        return ctx.response_model.model_validate(parsed)
    except ValidationError as exc:
        return await _retry_after_validation_failure(performer, ctx, cleaned, exc)


async def _send_json_strict(performer: "BasePerformer", ctx: _RetryContext) -> Any:
    """Run strict structured outputs, retrying once only for malformed JSON.

    The provider guarantees the shape, so a schema failure raises at once;
    a decode failure on the last attempt raises too.
    """
    response_model = ctx.response_model
    output_format = OutputFormat(schema=response_model.model_json_schema(), schema_name=response_model.__name__)
    response = await _call_llm(
        performer,
        user_message=ctx.user_message,
        conversation=ctx.conversation,
        output_format=output_format,
        overrides=None if ctx.max_tokens is None else {"max_tokens": ctx.max_tokens},
    )
    try:
        payload = json.loads(response.body)
    except json.JSONDecodeError as exc:
        if ctx.attempt + 1 >= _STRICT_ATTEMPTS:
            raise _strict_json_error(response.body, exc) from exc
        logger.warning(
            "Strict structured output returned malformed JSON on attempt {}/{}; retrying",
            ctx.attempt + 1,
            _STRICT_ATTEMPTS,
        )
        return await _send_json_strict(performer, ctx._replace(attempt=ctx.attempt + 1))
    try:
        return response_model.model_validate(payload)
    except ValidationError as exc:
        raise _strict_json_error(response.body, exc) from exc


async def _call_llm(
    performer: "BasePerformer",
    *,
    user_message: str,
    conversation: list[Message] | None,
    output_format: OutputFormat | None,
    overrides: dict[str, Any] | None = None,
) -> LLMResponse:
    """Single LLM-call site shared by ``_send``, ``_send_json``, and ``_send_tool``.

    Keeps timing and ``_record_llm_call`` bookkeeping consistent. ``overrides``
    (``temperature``/``max_tokens``/``on_delta``) are forwarded to the client verbatim.
    """
    messages = list(conversation or [])
    messages.append(Message(role=Role.USER, body=user_message))
    system_prompt = performer.system_prompt_template.render(**performer._system_prompt_vars)

    call_kwargs: dict[str, Any] = {
        "messages": messages,
        "system_prompt": system_prompt,
        "output_format": output_format,
    }
    if overrides:
        call_kwargs.update(overrides)

    start = time.monotonic()
    if "on_delta" in call_kwargs:
        # Streaming is plain-text only, so the stream API takes no output format.
        call_kwargs.pop("output_format")
        response: LLMResponse = await performer.llm_client.stream_message(**call_kwargs)
    else:
        response = await performer.llm_client.send_message(**call_kwargs)
    response.usage["duration_ms"] = int((time.monotonic() - start) * 1000)

    _record_llm_call(
        type(performer).__name__,
        response.model or performer.llm_client.model,
        response,
        system_prompt,
        messages,
    )
    return response


class BasePerformer(ABC):
    """Abstract base for every agent in the theater; subclasses implement ``act()``."""

    # Plain-text ``_send`` calls feed the live turn stream (only the Narrator's prose is player-facing).
    streams_text = False

    def __init__(
        self,
        *,
        llm_client: BaseLLMClient,
        system_prompt_template: PromptTemplate,
        tags: list[str] | None = None,
    ):
        self.llm_client = llm_client
        self.system_prompt_template = system_prompt_template
        self.tags: list[str] = tags or []
        self._system_prompt_vars: dict[str, str] = {}

    def set_context(self, **kwargs: str) -> None:
        """Set / update variables used to render the system prompt template."""
        self._system_prompt_vars.update(kwargs)

    async def execute(self, input_data: Any, context: dict | None = None) -> Any:
        """Run this agent's ``act()`` while tracking the call chain.

        The ContextVar token restores the previous agent stack exactly, even if ``act()`` raises.
        """
        new_stack = list(call_logger.agent_stack.get(None) or [])
        new_stack.append(type(self).__name__)
        parent = _parent_agent(new_stack)
        token = call_logger.agent_stack.set(new_stack)
        start = time.monotonic()
        logger.info("agent={} parent={} | start", new_stack[-1], parent)
        try:
            act_response = await self.act(input_data, context or {})
        except Exception as exc:
            logger.exception(
                "agent={} parent={} | error | exc_type={} | duration_ms={}",
                new_stack[-1],
                parent,
                type(exc).__name__,
                int((time.monotonic() - start) * 1000),
            )
            raise
        else:
            logger.info(
                "agent={} parent={} | done | duration_ms={}",
                new_stack[-1],
                parent,
                int((time.monotonic() - start) * 1000),
            )
            return act_response
        finally:
            call_logger.agent_stack.reset(token)

    @abstractmethod
    async def act(self, input_data: Any, context: dict) -> Any:
        """Perform this agent's primary action."""
        ...

    async def _send(
        self,
        user_message: str,
        conversation: list[Message] | None = None,
        response_format: dict[str, Any] | None = None,
        temperature: float | None = None,
        max_tokens: int | None = None,
    ) -> str:
        """Send a message with this agent's system prompt; streams when :attr:`streams_text` is set."""
        output_format = OutputFormat(response_format=response_format) if response_format else None
        overrides: dict[str, Any] = {}
        if temperature is not None:
            overrides["temperature"] = temperature
        if max_tokens is not None:
            overrides["max_tokens"] = max_tokens
        on_delta = turn_stream.delta_handler() if self.streams_text else None
        if on_delta is not None:
            overrides["on_delta"] = on_delta
        response = await _call_llm(
            self,
            user_message=user_message,
            conversation=conversation,
            output_format=output_format,
            overrides=overrides or None,
        )
        return response.body

    async def _send_tool(
        self,
        user_message: str,
        tools: list[Tool],
        conversation: list[Message] | None = None,
    ) -> ToolCall:
        """Send a message and return the first tool call the LLM made.

        Raises :class:`LLMJSONError` (prose body as ``raw_response``) when the model answered in prose.
        """
        output_format = OutputFormat(tools=tuple(tools), tool_choice="required")
        response = await _call_llm(
            self,
            user_message=user_message,
            conversation=conversation,
            output_format=output_format,
        )
        if not response.tool_calls:
            raise LLMJSONError(
                "Agent returned no tool call when one was required.",
                raw_response=response.body,
            )
        return response.tool_calls[0]

    async def _send_json(
        self,
        user_message: str,
        conversation: list[Message] | None = None,
        retries: int = 2,
        *,
        response_model: type[BaseModelT],
        max_tokens: int | None = None,
    ) -> BaseModelT:
        """Send a message expecting JSON back, preferring strict structured outputs.

        Strict path first (schema sent to the provider). On ``NotImplementedError``
        degrade to ``json_object`` prompting, where validation errors retry with
        the bad response plus feedback appended to the conversation.
        """
        ctx = _RetryContext(
            user_message=user_message,
            conversation=conversation,
            retries=retries,
            response_model=response_model,
            max_tokens=max_tokens,
        )
        try:
            return await _send_json_strict(self, ctx)
        except NotImplementedError:
            logger.info(
                "Strict structured outputs unavailable for {}; falling back to prompt-based JSON",
                type(self).__name__,
            )
        return await _send_json_prompt_fallback(self, ctx)
