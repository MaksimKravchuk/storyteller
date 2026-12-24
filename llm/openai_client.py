from __future__ import annotations

from collections.abc import Awaitable, Callable, Mapping
from functools import partial
from typing import Any

from loguru import logger

from llm._openai_tools import parse_tool_calls, strict_response_format, wire_tool_choice, wire_tools
from llm.base_client import BaseLLMClient, OutputFormat
from llm.message import LLMResponse, Message
from llm.retry import call_with_retry

_SYSTEM_PROMPT_LOG_CHARS = 200

# SDK default is 600 s; retries live only in ``llm.retry.call_with_retry`` so they don't multiply.
_REQUEST_TIMEOUT_S = 120
# Pinned to ``reasoning_effort: none``: with reasoning on, Chat Completions rejects ``temperature`` and
# function calling, which every performer relies on (ADR-0018).
_REASONING_NONE_MODEL_PREFIXES = ("gpt-6-luna",)
# Models that reject ``none``; ``low`` is the closest to no reasoning (ADR-0019).
_REASONING_LOW_MODEL_PREFIXES = ("gpt-6-astra", "gpt-6.1-sol", "gpt-6.2-sol")


def _usage_dict(usage: Any) -> dict[str, int]:
    """Token counts from an OpenAI ``usage`` object (zeros when the API omitted it)."""
    if not usage:
        return {"prompt_tokens": 0, "completion_tokens": 0}
    return {"prompt_tokens": usage.prompt_tokens, "completion_tokens": usage.completion_tokens}


def _sanitize(text: str) -> str:
    """Replace lone surrogates and strip JSON-illegal control characters (keeping tab/newline/CR)."""
    cleaned = text.encode("utf-8", "surrogatepass").decode("utf-8", "replace")
    return "".join(ch for ch in cleaned if (ch >= "\x20" and ch != "\x7f") or ch in "\t\n\r")


class OpenAIClient(BaseLLMClient):
    """OpenAI Chat Completions; also serves OpenRouter and DeepSeek through ``base_url``."""

    def __init__(
        self,
        model: str = "gpt-6-luna",
        api_key: str | None = None,
        base_url: str | None = None,
        extra_headers: Mapping[str, str] | None = None,
        **kwargs: Any,
    ):
        super().__init__(model=model, api_key=api_key, **kwargs)
        from openai import AsyncOpenAI

        client_kwargs: dict[str, Any] = {"api_key": self.api_key, "timeout": _REQUEST_TIMEOUT_S, "max_retries": 0}
        if base_url is not None:
            client_kwargs["base_url"] = base_url
        if extra_headers:
            client_kwargs["default_headers"] = extra_headers
        self._client = AsyncOpenAI(**client_kwargs)

    async def send_message(
        self,
        messages: list[Message],
        system_prompt: str = "",
        temperature: float | None = None,
        max_tokens: int | None = None,
        output_format: OutputFormat | None = None,
    ) -> LLMResponse:
        kwargs = self._build_request_kwargs(messages, system_prompt, temperature, max_tokens, output_format)
        response = await self._create(kwargs, system_prompt)
        message = response.choices[0].message
        return LLMResponse(
            body=message.content or "",
            usage=_usage_dict(response.usage),
            model=response.model,
            tool_calls=parse_tool_calls(message),
        )

    async def stream_message(
        self,
        messages: list[Message],
        on_delta: Callable[[str], Awaitable[None]],
        system_prompt: str = "",
        max_tokens: int | None = None,
    ) -> LLMResponse:
        """Stream a plain-text completion; only opening the stream is retried, never a half-sent body."""
        kwargs = self._build_request_kwargs(messages, system_prompt, None, max_tokens, None)
        kwargs.update(stream=True, stream_options={"include_usage": True})
        parts: list[str] = []
        usage = None
        model = self.model
        async for chunk in await self._create(kwargs, system_prompt):
            model = chunk.model or model
            usage = chunk.usage or usage
            text = chunk.choices[0].delta.content if chunk.choices else None
            if text:
                parts.append(text)
                await on_delta(text)
        return LLMResponse(body="".join(parts), usage=_usage_dict(usage), model=model)

    async def _create(self, kwargs: dict[str, Any], system_prompt: str) -> Any:
        """Call Chat Completions, retrying 5xx, 429 and network errors; log what the API rejected."""
        from openai import APIConnectionError, APIStatusError, InternalServerError, RateLimitError

        try:
            return await call_with_retry(
                partial(self._client.chat.completions.create, **kwargs),
                (InternalServerError, APIConnectionError, RateLimitError),
                "openai_client",
            )
        except APIStatusError as exc:
            logger.error(
                "OpenAI API error | model={} status={} "
                "has_response_format={} num_messages={} temperature={} "
                "max_completion_tokens={} system_prompt[:{}]={!r} body={!r}",
                self.model,
                exc.status_code,
                "response_format" in kwargs,
                len(kwargs["messages"]),
                kwargs.get("temperature"),
                kwargs["max_completion_tokens"],
                _SYSTEM_PROMPT_LOG_CHARS,
                system_prompt[:_SYSTEM_PROMPT_LOG_CHARS],
                exc.body or str(exc),
            )
            raise

    def _build_request_kwargs(
        self,
        messages: list[Message],
        system_prompt: str,
        temperature: float | None,
        max_tokens: int | None,
        output_format: OutputFormat | None,
    ) -> dict[str, Any]:
        """Build the kwargs dict handed to ``chat.completions.create``."""
        kwargs: dict[str, Any] = {
            "model": self.model,
            "messages": self._format_messages(messages, system_prompt),
            "max_completion_tokens": self.max_tokens if max_tokens is None else max_tokens,
        }
        if self.model.startswith(_REASONING_LOW_MODEL_PREFIXES):
            kwargs["reasoning_effort"] = "low"
        else:
            kwargs["temperature"] = self.temperature if temperature is None else temperature
        if self.model.startswith(_REASONING_NONE_MODEL_PREFIXES):
            kwargs["reasoning_effort"] = "none"
        if output_format is None:
            return kwargs
        if output_format.schema is not None:
            kwargs["response_format"] = strict_response_format(
                output_format.schema, output_format.schema_name or "Response"
            )
        elif output_format.response_format is not None:
            kwargs["response_format"] = output_format.response_format
        if output_format.tools:
            kwargs["tools"] = wire_tools(output_format.tools)
            if output_format.tool_choice is not None:
                kwargs["tool_choice"] = wire_tool_choice(output_format.tool_choice)
        return kwargs

    def _format_messages(self, messages: list[Message], system_prompt: str = "") -> list[dict[str, str]]:
        formatted = [{"role": msg.role.value, "content": _sanitize(msg.body)} for msg in messages]
        if system_prompt:
            formatted.insert(0, {"role": "system", "content": _sanitize(system_prompt)})
        return formatted
