from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable

from llm.message import LLMResponse, Message, OutputFormat


class LLMJSONError(ValueError):
    """Raised when an LLM fails to produce valid JSON / schema after retries; carries the last raw response."""

    def __init__(self, message: str, raw_response: str):
        super().__init__(message)
        self.raw_response = raw_response


class BaseLLMClient(ABC):
    """Provider-agnostic LLM interface all agents talk through."""

    def __init__(
        self,
        model: str,
        api_key: str | None = None,
        temperature: float = 0.7,
        max_tokens: int = 2048,
        supports_structured_output: bool = True,
    ):
        self.model = model
        self.api_key = api_key
        self.temperature = temperature
        self.max_tokens = max_tokens
        self.supports_structured_output = supports_structured_output

    @abstractmethod
    async def send_message(
        self,
        messages: list[Message],
        system_prompt: str = "",
        temperature: float | None = None,
        max_tokens: int | None = None,
        output_format: OutputFormat | None = None,
    ) -> LLMResponse:
        """Send messages and return the model response.

        A set ``output_format.schema`` must be honored or raise ``NotImplementedError`` so callers can
        fall back; tool results arrive decoded on :attr:`LLMResponse.tool_calls`.
        """
        ...

    async def stream_message(
        self,
        messages: list[Message],
        on_delta: Callable[[str], Awaitable[None]],
        system_prompt: str = "",
        max_tokens: int | None = None,
    ) -> LLMResponse:
        """Send a plain-text request, feeding body chunks to ``on_delta`` as they arrive.

        This default delivers the whole body as one chunk for providers without native streaming.
        """
        response = await self.send_message(messages, system_prompt=system_prompt, max_tokens=max_tokens)
        await on_delta(response.body)
        return response
