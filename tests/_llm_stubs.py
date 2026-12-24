"""Shared SDK stubs for the OpenAI / Anthropic client tests.

``install_*_sdk_mock`` patches nothing by itself: it returns
``(sdk_class, create_mock)`` for the caller to ``patch(OPENAI_CTOR, ...)``.
``openai_send`` / ``anthropic_send`` do the whole patch → construct →
``send_message`` round-trip and return ``(result, create_mock)``.
"""

from __future__ import annotations

from collections.abc import Callable
from operator import attrgetter
from types import SimpleNamespace
from typing import Any, TypeVar
from unittest.mock import AsyncMock, MagicMock, patch

import httpx

from llm import message as msg
from llm.anthropic_client import AnthropicClient
from llm.openai_client import OpenAIClient

OPENAI_CTOR = "openai.AsyncOpenAI"
ANTHROPIC_CTOR = "anthropic.AsyncAnthropic"
OPENAI_MODEL = "gpt-4"
ANTHROPIC_MODEL = "claude-sonnet-4-20250514"
_ErrorT = TypeVar("_ErrorT")


def user_msg(body: str = "hi") -> msg.Message:
    return msg.Message(role=msg.Role.USER, body=body)


def api_error(error_cls: Callable[..., _ErrorT], status_code: int, message: str = "bad") -> _ErrorT:
    """Build an SDK ``APIStatusError`` subclass around a stub httpx response."""
    response = httpx.Response(status_code, request=httpx.Request("POST", "https://llm.invalid/v1"))
    return error_cls(message, response=response, body=None)


def text_block(text: str) -> SimpleNamespace:
    return SimpleNamespace(type="text", text=text)


def tool_block(name: str = "noop", tool_input: dict | None = None, block_id: str = "toolu_x") -> SimpleNamespace:
    return SimpleNamespace(type="tool_use", name=name, input=tool_input or {}, id=block_id)


def openai_response(body: str | None = "hello", prompt_tokens: int = 11, completion_tokens: int = 3) -> SimpleNamespace:
    return SimpleNamespace(
        choices=[SimpleNamespace(message=SimpleNamespace(content=body, tool_calls=None))],
        usage=SimpleNamespace(prompt_tokens=prompt_tokens, completion_tokens=completion_tokens),
        model=OPENAI_MODEL,
    )


def anthropic_response(blocks: list[SimpleNamespace] | None = None) -> SimpleNamespace:
    return SimpleNamespace(
        content=[text_block("hello")] if blocks is None else blocks,
        usage=SimpleNamespace(input_tokens=7, output_tokens=2),
        model=ANTHROPIC_MODEL,
    )


def install_sdk_mock(create_path: str, response: object, side_effect: object = None) -> tuple[MagicMock, AsyncMock]:
    """Return ``(sdk_class, create_mock)`` with ``create_mock`` wired at ``create_path`` on the SDK instance."""
    sdk_class = MagicMock()
    create_mock = AsyncMock(return_value=response, side_effect=side_effect)
    owner_path, leaf = create_path.rsplit(".", 1)
    setattr(attrgetter(owner_path)(sdk_class.return_value), leaf, create_mock)
    return sdk_class, create_mock


def install_openai_sdk_mock(response: object = None, side_effect: object = None) -> tuple[MagicMock, AsyncMock]:
    payload = openai_response() if response is None else response
    return install_sdk_mock("chat.completions.create", payload, side_effect)


def install_anthropic_sdk_mock(
    response: object = None,
    side_effect: object = None,
    *,
    beta: bool = False,
) -> tuple[MagicMock, AsyncMock]:
    """Wire ``messages.create`` (or ``beta.messages.create`` when ``beta``) on a stub AsyncAnthropic."""
    payload = anthropic_response() if response is None else response
    return install_sdk_mock("beta.messages.create" if beta else "messages.create", payload, side_effect)


async def openai_send(model: str = OPENAI_MODEL, response: object = None, **send_kwargs: Any) -> tuple[Any, AsyncMock]:
    """Send one message through a stubbed OpenAIClient; return ``(result, create_mock)``."""
    sdk_class, create_mock = install_openai_sdk_mock(response)
    with patch(OPENAI_CTOR, sdk_class):
        client = OpenAIClient(model=model, api_key="k")
        send_kwargs.setdefault("messages", [user_msg()])
        return await client.send_message(**send_kwargs), create_mock


async def anthropic_send(
    model: str = ANTHROPIC_MODEL,
    response: object = None,
    *,
    beta: bool = False,
    side_effect: object = None,
    **send_kwargs: Any,
) -> tuple[Any, AsyncMock]:
    """Send one message through a stubbed AnthropicClient; return ``(result, create_mock)``."""
    sdk_class, create_mock = install_anthropic_sdk_mock(response, side_effect, beta=beta)
    with patch(ANTHROPIC_CTOR, sdk_class):
        client = AnthropicClient(model=model, api_key="k")
        send_kwargs.setdefault("messages", [user_msg()])
        return await client.send_message(**send_kwargs), create_mock
