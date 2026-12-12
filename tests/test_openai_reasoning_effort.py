"""Tests for the reasoning_effort pin OpenAIClient sends for GPT-6 Luna (ADR-0018)."""

from __future__ import annotations

from unittest.mock import patch

import allure
import pytest

from config import Config, resolve_model_config
from db.repo_settings import ALLOWED_ROLES
from llm.base_client import OutputFormat
from llm.factory import create_llm_client
from llm.message import Tool
from tests._llm_stubs import OPENAI_CTOR, install_openai_sdk_mock, openai_send, user_msg

_GPT6_LUNA = "gpt-6-luna"
_ROLE_MODEL_FIELDS = tuple(sorted("{0}_model".format(role) for role in ALLOWED_ROLES))

pytestmark = [
    allure.epic("Engine & LLM Infrastructure"),
    allure.feature("OpenAI client — reasoning effort"),
    allure.story("Reasoning effort"),
    pytest.mark.asyncio,
]


@allure.title(
    "gpt-6-luna tool-call requests pin reasoning_effort to none so temperature and Chat Completions "
    "function calling stay valid",
)
async def test_gpt6_luna_pins_reasoning_effort_none() -> None:
    tool = Tool(name="move", description="Player moves.", parameters_schema={"type": "object", "properties": {}})
    _, create_mock = await openai_send(
        _GPT6_LUNA,
        temperature=0.2,
        output_format=OutputFormat(tools=(tool,), tool_choice="required"),
    )
    kwargs = create_mock.call_args.kwargs
    assert kwargs["reasoning_effort"] == "none"
    assert kwargs["temperature"] == pytest.approx(0.2)
    assert kwargs["tool_choice"] == "required"


@allure.title("Models that already default to no reasoning are sent without a reasoning_effort field")
@pytest.mark.parametrize("model", ["gpt-5.4-mini", "gpt-4", "deepseek-chat"])
async def test_other_models_omit_reasoning_effort(model: str) -> None:
    _, create_mock = await openai_send(model)
    assert "reasoning_effort" not in create_mock.call_args.kwargs


@allure.title("Every default role model reaches the OpenAI wire with reasoning_effort pinned to none")
@pytest.mark.parametrize("role_field", _ROLE_MODEL_FIELDS)
async def test_default_role_model_pins_reasoning_none_on_wire(role_field: str) -> None:
    sdk_class, create_mock = install_openai_sdk_mock()
    model_config = resolve_model_config(Config.model_fields[role_field].default)
    with patch(OPENAI_CTOR, sdk_class):
        client = create_llm_client(model_config, api_key="k")
        await client.send_message(messages=[user_msg()])
    assert create_mock.call_args.kwargs["reasoning_effort"] == "none"


@allure.title("Reasoning-only GPT-6 models get reasoning_effort=low and no temperature, which they reject")
@pytest.mark.parametrize("model", ["gpt-6-astra", "gpt-6.1-sol"])
async def test_reasoning_only_models_send_low_effort_without_temperature(model: str) -> None:
    _, create_mock = await openai_send(model, temperature=0.2)
    kwargs = create_mock.call_args.kwargs
    assert kwargs["reasoning_effort"] == "low"
    assert "temperature" not in kwargs
