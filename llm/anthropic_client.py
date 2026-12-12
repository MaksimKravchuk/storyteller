from __future__ import annotations

import contextlib
import types
from typing import Any, Awaitable, Callable

from loguru import logger

from llm._anthropic_schema import harden_anthropic_schema
from llm.base_client import BaseLLMClient, OutputFormat
from llm.message import LLMResponse, Message, Role, Tool, ToolCall
from llm.retry import call_with_retry

# Claude models whose thinking cannot be switched off and which reject
# ``temperature``. ``low`` effort is the closest they get to the no-thinking
# calls performers and judges were written for (ADR-0019).
_ALWAYS_THINKING_MODEL_PREFIXES = ("claude-opus-5-5", "claude-sonnet-5-5")

_KEY_TYPE = "type"
_TYPE_TOOL = "tool"
_TYPE_AUTO = "auto"
_TYPE_ANY = "any"
_TYPE_NONE = "none"

# 400-body marker for a schema over the strict beta's grammar budget; mapped to ``NotImplementedError``
# so ``_send_json`` falls back to prompt-based JSON.
_SCHEMA_TOO_COMPLEX_MARKER = "Schema is too complex"


_NAMED_CHOICE_MAP: types.MappingProxyType[str, dict[str, Any]] = types.MappingProxyType(
    {
        "auto": {_KEY_TYPE: _TYPE_AUTO},
        "required": {_KEY_TYPE: _TYPE_ANY},
        "none": {_KEY_TYPE: _TYPE_NONE},
    }
)

_WireTools = list[dict[str, Any]]


def _build_tools(tools: tuple[Tool, ...] | None) -> _WireTools | None:
    """Translate tool definitions into Anthropic's ``tools`` payload (raw schema as ``input_schema``)."""
    if not tools:
        return None
    return [
        {
            "name": tool.name,
            "description": tool.description,
            "input_schema": tool.parameters_schema,
        }
        for tool in tools
    ]


def _build_tool_choice(tool_choice: str | None) -> dict[str, Any] | None:
    """Translate the portable ``tool_choice`` knob into Anthropic's shape (``"required"`` → ``any``)."""
    if tool_choice is None:
        return None
    mapped = _NAMED_CHOICE_MAP.get(tool_choice)
    if mapped is not None:
        return mapped
    return {_KEY_TYPE: _TYPE_TOOL, "name": tool_choice}


async def _call_with_retry(create: Callable[[], Awaitable[Any]]) -> Any:
    """Retry Anthropic 5xx (incl. the transient 503 grammar-compilation error), 429 and network errors."""
    from anthropic import APIConnectionError, InternalServerError, RateLimitError

    return await call_with_retry(create, (InternalServerError, APIConnectionError, RateLimitError), "anthropic_client")


def _parse_tool_calls(response: Any) -> list[ToolCall]:
    """Extract ``ToolCall`` objects from the ``tool_use`` blocks of an Anthropic response."""
    parsed: list[ToolCall] = []
    for block in response.content:
        if getattr(block, _KEY_TYPE, None) != "tool_use":
            continue
        arguments = getattr(block, "input", None) or {}
        parsed.append(
            ToolCall(
                name=block.name,
                arguments=arguments if isinstance(arguments, dict) else {"__raw__": arguments},
                call_id=getattr(block, "id", None),
            ),
        )
    return parsed


def _to_llm_response(response: Any) -> LLMResponse:
    """Assemble an :class:`LLMResponse` from an Anthropic ``Message``."""
    response_text = ""
    for block in response.content:
        if block.type == "text":
            response_text += block.text

    return LLMResponse(
        body=response_text,
        usage={
            "prompt_tokens": response.usage.input_tokens,
            "completion_tokens": response.usage.output_tokens,
        },
        model=response.model,
        tool_calls=_parse_tool_calls(response),
    )


_REQUEST_TIMEOUT_S = 120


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

        # SDK default is 600 s; retries live only in ``llm.retry.call_with_retry`` so they don't multiply.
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
        if output_format is not None and output_format.schema is not None:
            self._guard_strict_supported(output_format.schema_name)
        kwargs = self._build_request_kwargs(
            messages,
            system_prompt,
            temperature,
            max_tokens,
            output_format,
        )
        if output_format is not None and output_format.schema is not None:
            hardened_schema = harden_anthropic_schema(output_format.schema)
            kwargs["output_format"] = {_KEY_TYPE: "json_schema", "schema": hardened_schema}
            response = await self._send_strict(kwargs, output_format.schema_name)
        else:
            response = await _call_with_retry(lambda: self._client.messages.create(**kwargs))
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

    def _guard_strict_supported(self, schema_name: str | None) -> None:
        """Raise ``NotImplementedError`` if the model lacks strict outputs or the schema is quarantined."""
        if not self.supports_structured_output:
            raise NotImplementedError(
                "structured outputs not supported for model={0}".format(self.model),
            )
        if schema_name and schema_name in self._schemas_skip_strict:
            raise NotImplementedError(
                "schema {0!r} previously rejected as too complex; using prompt fallback".format(schema_name),
            )

    async def _send_strict(self, kwargs: dict[str, Any], schema_name: str | None) -> Any:
        """Call the beta endpoint, quarantining and translating schema-complexity 400s.

        Other errors propagate unchanged.
        """
        from anthropic import BadRequestError

        try:
            return await _call_with_retry(lambda: self._client.beta.messages.create(**kwargs))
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
                "schema {0!r} too complex for Anthropic strict mode".format(schema_name),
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
            kwargs["tools"] = _build_tools(output_format.tools)
            wire_tool_choice = _build_tool_choice(output_format.tool_choice)
            if wire_tool_choice is not None:
                kwargs["tool_choice"] = wire_tool_choice
        return kwargs

    def _format_messages(self, messages: list[Message]) -> list[dict[str, str]]:
        """Format messages for the Anthropic API (system prompt travels separately)."""
        formatted: list[dict[str, str]] = []
        for msg in messages:
            role = "user" if msg.role == Role.USER else "assistant"
            formatted.append({"role": role, "content": msg.body})
        return formatted
