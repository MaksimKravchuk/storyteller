from __future__ import annotations

import contextlib
from collections.abc import Awaitable, Callable
from functools import partial
from typing import Any

from loguru import logger
from pydantic import JsonValue

from llm._anthropic_schema import harden_anthropic_schema
from llm.base_client import BaseLLMClient, OutputFormat
from llm.message import LLMResponse, Message, Role, ToolCall
from llm.retry import call_with_retry

# SDK default is 600 s; retries live only in ``llm.retry.call_with_retry`` so they don't multiply.
_REQUEST_TIMEOUT_S = 120
# Claude models whose thinking cannot be switched off and which reject
# ``temperature``. ``low`` effort is the closest they get to the no-thinking
# calls performers and judges were written for (ADR-0019).
_ALWAYS_THINKING_MODEL_PREFIXES = ("claude-opus-5-5", "claude-sonnet-5-5")

# 400-body marker for a schema over the strict beta's grammar budget; mapped to ``NotImplementedError``
# so ``_send_json`` falls back to prompt-based JSON.
_SCHEMA_TOO_COMPLEX_MARKER = "Schema is too complex"

# Portable ``tool_choice`` modes in Anthropic's shape; any other value names a tool.
_TOOL_CHOICE_MODES = {"auto": {"type": "auto"}, "required": {"type": "any"}, "none": {"type": "none"}}


async def _call_with_retry(create: Callable[[], Awaitable[Any]]) -> Any:
    """Retry Anthropic 5xx (incl. the transient 503 grammar-compilation error), 429 and network errors."""
    from anthropic import APIConnectionError, InternalServerError, RateLimitError

    return await call_with_retry(create, (InternalServerError, APIConnectionError, RateLimitError), "anthropic_client")


def _tool_call(block: Any) -> ToolCall:
    arguments: JsonValue = block.input or {}
    return ToolCall(
        name=block.name,
        arguments=arguments if isinstance(arguments, dict) else {"__raw__": arguments},
        call_id=block.id,
    )


def _to_llm_response(response: Any) -> LLMResponse:
    """Assemble an :class:`LLMResponse` from an Anthropic ``Message``."""
    return LLMResponse(
        body="".join(block.text for block in response.content if block.type == "text"),
        usage={
            "prompt_tokens": response.usage.input_tokens,
            "completion_tokens": response.usage.output_tokens,
        },
        model=response.model,
        tool_calls=[_tool_call(block) for block in response.content if block.type == "tool_use"],
    )


class AnthropicClient(BaseLLMClient):
    """Anthropic API provider (Claude models)."""

    def __init__(
        self,
        model: str = "claude-sonnet-4-20250514",
        api_key: str | None = None,
        **kwargs: Any,
    ):
        super().__init__(model=model, api_key=api_key, **kwargs)
        from anthropic import AsyncAnthropic

        self._client = AsyncAnthropic(api_key=self.api_key, timeout=_REQUEST_TIMEOUT_S, max_retries=0)
        # Schemas already rejected as "too complex"; skip the strict path for them.
        self._schemas_skip_strict: set[str] = set()

    async def send_message(
        self,
        messages: list[Message],
        system_prompt: str = "",
        temperature: float | None = None,
        max_tokens: int | None = None,
        output_format: OutputFormat | None = None,
    ) -> LLMResponse:
        kwargs = self._build_request_kwargs(messages, system_prompt, temperature, max_tokens, output_format)
        if output_format is not None and output_format.schema is not None:
            response = await self._send_strict(kwargs, output_format.schema, output_format.schema_name)
        else:
            response = await _call_with_retry(partial(self._client.messages.create, **kwargs))
        return _to_llm_response(response)

    async def stream_message(
        self,
        messages: list[Message],
        on_delta: Callable[[str], Awaitable[None]],
        system_prompt: str = "",
        max_tokens: int | None = None,
    ) -> LLMResponse:
        """Stream a plain-text completion; only opening the stream is retried, never a half-sent body."""
        kwargs = self._build_request_kwargs(messages, system_prompt, None, max_tokens, None)
        async with contextlib.AsyncExitStack() as stack:
            stream = await _call_with_retry(
                lambda: stack.enter_async_context(self._client.messages.stream(**kwargs)),
            )
            async for text in stream.text_stream:
                await on_delta(text)
            response = await stream.get_final_message()
        return _to_llm_response(response)

    async def _send_strict(self, kwargs: dict[str, Any], schema: dict[str, Any], schema_name: str | None) -> Any:
        """Call the structured-output beta endpoint.

        Raises ``NotImplementedError`` when the model lacks strict outputs or the API calls the schema too
        complex; the schema is then quarantined so later calls skip the round trip. Other errors propagate.
        """
        from anthropic import BadRequestError

        if not self.supports_structured_output:
            raise NotImplementedError(f"structured outputs not supported for model={self.model}")
        if schema_name in self._schemas_skip_strict:
            raise NotImplementedError(
                f"schema {schema_name!r} previously rejected as too complex; using prompt fallback",
            )
        output_format = {"type": "json_schema", "schema": harden_anthropic_schema(schema)}
        try:
            return await _call_with_retry(
                partial(self._client.beta.messages.create, **kwargs, output_format=output_format)
            )
        except BadRequestError as exc:
            if _SCHEMA_TOO_COMPLEX_MARKER not in str(exc):
                raise
            if schema_name:
                self._schemas_skip_strict.add(schema_name)
            logger.warning(
                "Anthropic rejected schema {!r} as too complex; falling back to prompt-based JSON",
                schema_name,
            )
            raise NotImplementedError(
                f"schema {schema_name!r} too complex for Anthropic strict mode",
            ) from exc

    def _build_request_kwargs(
        self,
        messages: list[Message],
        system_prompt: str,
        temperature: float | None,
        max_tokens: int | None,
        output_format: OutputFormat | None,
    ) -> dict[str, Any]:
        """Build the kwargs dict handed to ``messages.create``."""
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": self._format_messages(messages),
            "max_tokens": self.max_tokens if max_tokens is None else max_tokens,
        }
        if self.model.startswith(_ALWAYS_THINKING_MODEL_PREFIXES):
            kwargs["output_config"] = {"effort": "low"}
        else:
            kwargs["temperature"] = self.temperature if temperature is None else temperature
        if system_prompt:
            kwargs["system"] = system_prompt
        if output_format is not None and output_format.tools:
            kwargs["tools"] = [
                {"name": tool.name, "description": tool.description, "input_schema": tool.parameters_schema}
                for tool in output_format.tools
            ]
            tool_choice = output_format.tool_choice
            if tool_choice is not None:
                kwargs["tool_choice"] = _TOOL_CHOICE_MODES.get(tool_choice, {"type": "tool", "name": tool_choice})
        return kwargs

    def _format_messages(self, messages: list[Message]) -> list[dict[str, str]]:
        """Format messages for the Anthropic API (system prompt travels separately)."""
        return [{"role": "user" if msg.role == Role.USER else "assistant", "content": msg.body} for msg in messages]
