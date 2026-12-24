"""Base class for all theater agents (performers)."""

import json
import re
import time
from abc import ABC, abstractmethod
from typing import Any, TypeVar

from loguru import logger
from pydantic import BaseModel, ValidationError

from cast import _reliability_metrics
from llm import call_logger, turn_stream
from llm.base_client import BaseLLMClient, LLMJSONError, OutputFormat
from llm.message import LLMResponse, Message, Role, Tool, ToolCall
from prompts.base_template import PromptTemplate

_LOG_PREVIEW_CHARS = 200
_VALIDATION_ERROR_PREVIEW_CHARS = 400
_VALIDATION_FEEDBACK_TEMPLATE = (
    "Your JSON was structurally valid but failed schema validation:\n"
    "{0}\n"
    "Return the same response corrected to match the schema, as JSON only."
)
# Strict structured outputs retry once, and only for malformed JSON.
_STRICT_ATTEMPTS = 2

BaseModelT = TypeVar("BaseModelT", bound=BaseModel)

_MARKDOWN_FENCE_RE = re.compile(r"^```[a-zA-Z]*\s*\n?(.*?)\n?```", re.DOTALL)


def _strip_markdown_fence(text: str) -> str:
    """Strip a markdown code fence from an LLM response, returning bare content."""
    stripped = text.strip()
    match = _MARKDOWN_FENCE_RE.match(stripped)
    return match.group(1).strip() if match else stripped


def _parent_agent(stack: list[str]) -> str | None:
    """Return the agent that called the innermost agent on ``stack``, if any."""
    return stack[-2] if len(stack) >= 2 else None


def _render_response_content(response: LLMResponse) -> str:
    """Render the admin log's ``response_content``: ``[tool:<name>] {args}`` lines, then any body prose."""
    lines = [
        f"[tool:{call.name}] {json.dumps(call.arguments, ensure_ascii=False, default=str)}"
        for call in response.tool_calls
    ]
    if response.body:
        lines.append(response.body)
    return "\n".join(lines)


def _record_llm_call(
    agent_name: str,
    model: str,
    response: LLMResponse,
    system_prompt: str,
    messages: list[Message],
) -> None:
    """Log the LLM call and capture details for the admin dashboard."""
    parent = _parent_agent(call_logger.agent_stack.get() or [])
    logger.info(
        "LLM | agent={} model={} parent={} | prompt_tokens={} completion_tokens={} duration_ms={}",
        agent_name,
        model,
        parent,
        response.usage.get("prompt_tokens"),
        response.usage.get("completion_tokens"),
        response.usage.get("duration_ms", 0),
    )
    session_id = call_logger.current_session_id.get()
    if session_id is None:
        return
    buf = call_logger.call_log_buffer.get()
    if buf is None:
        buf = list[dict[str, Any]]()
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


class BasePerformer(ABC):
    """Abstract base for every agent in the theater; subclasses implement ``act()``."""

    # Plain-text ``_send`` calls feed the live turn stream (only the Narrator's prose is player-facing).
    streams_text = False

    def __init__(self, *, llm_client: BaseLLMClient, system_prompt_template: PromptTemplate):
        self.llm_client = llm_client
        self.system_prompt_template = system_prompt_template
        self._system_prompt_vars: dict[str, str] = {}

    def set_context(self, **kwargs: str) -> None:
        """Set / update variables used to render the system prompt template."""
        self._system_prompt_vars.update(kwargs)

    def clear_context(self, *keys: str) -> None:
        """Drop variables a previous turn set, so the optional sections they feed do not outlive it."""
        for key in keys:
            self._system_prompt_vars.pop(key, None)

    async def execute(self, input_data: Any, context: dict[str, Any] | None = None) -> Any:
        """Run this agent's ``act()`` while tracking the call chain.

        The ContextVar token restores the previous agent stack exactly, even if ``act()`` raises.
        """
        name = type(self).__name__
        stack = [*(call_logger.agent_stack.get() or []), name]
        parent = _parent_agent(stack)
        token = call_logger.agent_stack.set(stack)
        start = time.monotonic()
        logger.info("agent={} parent={} | start", name, parent)
        try:
            result = await self.act(input_data, context or {})
        except Exception as exc:
            logger.exception(
                "agent={} parent={} | error | exc_type={} | duration_ms={}",
                name,
                parent,
                type(exc).__name__,
                int((time.monotonic() - start) * 1000),
            )
            raise
        else:
            logger.info(
                "agent={} parent={} | done | duration_ms={}",
                name,
                parent,
                int((time.monotonic() - start) * 1000),
            )
            return result
        finally:
            call_logger.agent_stack.reset(token)

    @abstractmethod
    async def act(self, input_data: Any, context: dict[str, Any]) -> Any:
        """Perform this agent's primary action."""
        ...

    async def _call_llm(
        self,
        user_message: str,
        conversation: list[Message] | None,
        output_format: OutputFormat | None,
        max_tokens: int | None = None,
    ) -> LLMResponse:
        """Make, time and log one LLM call; plain text streams when :attr:`streams_text` is set."""
        messages = [*(conversation or []), Message(role=Role.USER, body=user_message)]
        system_prompt = self.system_prompt_template.render(**self._system_prompt_vars)
        # Streaming is plain-text only: the stream API takes no output format.
        on_delta = turn_stream.delta_handler() if self.streams_text and output_format is None else None

        start = time.monotonic()
        if on_delta is None:
            response = await self.llm_client.send_message(
                messages=messages,
                system_prompt=system_prompt,
                output_format=output_format,
                max_tokens=max_tokens,
            )
        else:
            response = await self.llm_client.stream_message(
                messages=messages,
                system_prompt=system_prompt,
                on_delta=on_delta,
                max_tokens=max_tokens,
            )
        response.usage["duration_ms"] = int((time.monotonic() - start) * 1000)

        _record_llm_call(
            type(self).__name__,
            response.model or self.llm_client.model,
            response,
            system_prompt,
            messages,
        )
        return response

    async def _send(
        self,
        user_message: str,
        conversation: list[Message] | None = None,
        response_format: dict[str, Any] | None = None,
        max_tokens: int | None = None,
    ) -> str:
        """Send a message with this agent's system prompt and return the reply text."""
        output_format = OutputFormat(response_format=response_format) if response_format else None
        return (await self._call_llm(user_message, conversation, output_format, max_tokens)).body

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
        response = await self._call_llm(user_message, conversation, output_format)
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

        ``retries`` counts schema-validation retries on the prompt fallback, used when the
        provider raises ``NotImplementedError`` for a strict schema.
        """
        try:
            return await self._send_json_strict(user_message, conversation, response_model, max_tokens)
        except NotImplementedError:
            logger.info(
                "Strict structured outputs unavailable for {}; falling back to prompt-based JSON",
                type(self).__name__,
            )
        return await self._send_json_prompted(user_message, conversation, retries, response_model, max_tokens)

    async def _send_json_strict(
        self,
        user_message: str,
        conversation: list[Message] | None,
        response_model: type[BaseModelT],
        max_tokens: int | None,
    ) -> BaseModelT:
        """Send the schema to the provider, retrying once only for malformed JSON.

        The provider guarantees the shape, so a schema failure is a bug and raises at once.
        """
        output_format = OutputFormat(schema=response_model.model_json_schema(), schema_name=response_model.__name__)
        attempt = 0
        while True:
            attempt += 1
            response = await self._call_llm(user_message, conversation, output_format, max_tokens)
            try:
                return response_model.model_validate(json.loads(response.body))
            except (json.JSONDecodeError, ValidationError) as exc:
                if isinstance(exc, ValidationError) or attempt >= _STRICT_ATTEMPTS:
                    raise LLMJSONError(
                        f"Strict structured output failed validation: {exc}",
                        raw_response=response.body,
                    ) from exc
            logger.warning(
                "Strict structured output returned malformed JSON on attempt {}/{}; retrying",
                attempt,
                _STRICT_ATTEMPTS,
            )

    async def _send_json_prompted(
        self,
        user_message: str,
        conversation: list[Message] | None,
        retries: int,
        response_model: type[BaseModelT],
        max_tokens: int | None,
    ) -> BaseModelT:
        """Ask for ``json_object`` output; non-JSON raises, schema failures retry with the errors as feedback."""
        attempt = 0
        while True:
            attempt += 1
            raw = await self._send(
                user_message,
                conversation=conversation,
                response_format={"type": "json_object"},
                max_tokens=max_tokens,
            )
            cleaned = _strip_markdown_fence(raw)
            try:
                return response_model.model_validate(json.loads(cleaned))
            except json.JSONDecodeError as exc:
                raise LLMJSONError(
                    f"Agent returned non-JSON response on fallback path: {raw[:_LOG_PREVIEW_CHARS]}",
                    raw_response=raw,
                ) from exc
            except ValidationError as exc:
                errors = str(exc.errors())
                errors_preview = errors[:_VALIDATION_ERROR_PREVIEW_CHARS]
                logger.warning(
                    "LLM JSON failed schema validation on attempt {}/{}: {}", attempt, retries + 1, errors_preview
                )
                _reliability_metrics.record_retry(type(self).__name__, attempt)
                if attempt > retries:
                    raise LLMJSONError(
                        f"Agent failed schema validation after {retries + 1} attempts. Errors: {errors_preview}",
                        raw_response=cleaned,
                    ) from exc
            conversation = [
                *(conversation or []),
                Message(role=Role.ASSISTANT, body=cleaned),
                Message(role=Role.USER, body=_VALIDATION_FEEDBACK_TEMPLATE.format(errors)),
            ]
