"""Tests for llm.factory.create_llm_client — provider routing and parameter forwarding."""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, patch

import allure
import httpx
import pytest
from anthropic import RateLimitError

from cast import _reliability_metrics, director_tools as director_tools_mod, schemas as schemas_mod
from defaults.models import ModelConfig
from engine.factory import load_role_overrides
from llm import (
    anthropic_client as anthropic_client_mod,
    base_client as base_client_mod,
    factory as factory_mod,
    message as message_mod,
    openai_client as openai_client_mod,
)

BaseLLMClient = base_client_mod.BaseLLMClient
OutputFormat = base_client_mod.OutputFormat
LLMResponse = message_mod.LLMResponse
Message = message_mod.Message
ToolCall = message_mod.ToolCall

ACTION_TOOLS = director_tools_mod.ACTION_TOOLS
UnknownToolError = director_tools_mod.UnknownToolError
parse_tool_call = director_tools_mod.parse_tool_call
plan_mod = schemas_mod.action_plan

AnthropicClient = anthropic_client_mod.AnthropicClient
_call_with_retry = anthropic_client_mod._call_with_retry
_cached_client = factory_mod._cached_client
create_llm_client = factory_mod.create_llm_client
OpenAIClient = openai_client_mod.OpenAIClient

_DUMMY_KEY = "dummy"


async def _build_in_loop(config: ModelConfig) -> object:
    return create_llm_client(config, _DUMMY_KEY)


@pytest.fixture(autouse=True)
def _fresh_client_cache() -> None:
    """The factory caches clients process-wide; isolate each test."""
    _cached_client.cache_clear()


@pytest.fixture
def _sdk_env(monkeypatch: pytest.MonkeyPatch) -> None:
    """Ensure both SDKs find an API key so their constructors don't raise."""
    monkeypatch.setenv("OPENAI_API_KEY", _DUMMY_KEY)
    monkeypatch.setenv("ANTHROPIC_API_KEY", _DUMMY_KEY)


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("LLM provider factory")
class TestCreateLLMClient:
    @allure.story("Provider routing")
    @allure.title("create_llm_client returns an OpenAIClient when the provider is openai")
    def test_openai_provider(self, _sdk_env: None) -> None:
        config = ModelConfig(provider="openai", model_id="gpt-4", temperature=0.25, max_tokens=512)
        client = create_llm_client(config)
        assert isinstance(client, OpenAIClient)
        assert client.model == "gpt-4"
        assert client.temperature == pytest.approx(0.25)
        assert client.max_tokens == 512

    @allure.story("Provider routing")
    @allure.title("create_llm_client returns an AnthropicClient when the provider is anthropic")
    def test_anthropic_provider(self, _sdk_env: None) -> None:
        config = ModelConfig(
            provider="anthropic",
            model_id="claude-sonnet-4-20250514",
            temperature=0.5,
            max_tokens=1024,
        )
        client = create_llm_client(config)
        assert isinstance(client, AnthropicClient)
        assert client.model == "claude-sonnet-4-20250514"
        assert client.temperature == pytest.approx(0.5)
        assert client.max_tokens == 1024

    @allure.story("Provider routing")
    @allure.title("create_llm_client raises ValueError when the provider is unknown")
    def test_unknown_provider(self, _sdk_env: None) -> None:
        config = ModelConfig(provider="bogus", model_id="x")
        with pytest.raises(ValueError, match="Unknown LLM provider: bogus"):
            create_llm_client(config)

    @allure.story("API key forwarding")
    @allure.title("create_llm_client forwards an explicit api_key to the OpenAI client")
    def test_openai_api_key_forwarded(self, _sdk_env: None) -> None:
        config = ModelConfig(provider="openai", model_id="gpt-4")
        client = create_llm_client(config, api_key="sk-custom")
        assert client.api_key == "sk-custom"

    @allure.story("API key forwarding")
    @allure.title("create_llm_client forwards an explicit api_key to the Anthropic client")
    def test_anthropic_api_key_forwarded(self, _sdk_env: None) -> None:
        config = ModelConfig(provider="anthropic", model_id="claude-sonnet-4-20250514")
        client = create_llm_client(config, api_key="ant-custom")
        assert client.api_key == "ant-custom"

    @allure.story("Default temperature")
    @allure.title("create_llm_client preserves the 0.7 default temperature when none is specified")
    def test_default_temperature(self, _sdk_env: None) -> None:
        config = ModelConfig(provider="openai", model_id="gpt-4")
        client = create_llm_client(config)
        assert client.temperature == pytest.approx(0.7)

    @allure.story("Provider routing")
    @allure.title("create_llm_client returns an OpenAIClient for openrouter provider with correct model and params")
    def test_openrouter_provider(self, _sdk_env: None) -> None:
        config = ModelConfig(
            provider="openrouter",
            model_id="deepseek/deepseek-chat-v3.1",
            temperature=0.4,
            max_tokens=1024,
        )
        client = create_llm_client(config, api_key="or-key")
        assert isinstance(client, OpenAIClient)
        assert client.model == "deepseek/deepseek-chat-v3.1"
        assert client.api_key == "or-key"
        assert client.temperature == pytest.approx(0.4)
        assert client.max_tokens == 1024

    @allure.story("Provider routing")
    @allure.title("create_llm_client returns an OpenAIClient for deepseek provider with correct model and params")
    def test_deepseek_provider(self, _sdk_env: None) -> None:
        config = ModelConfig(
            provider="deepseek",
            model_id="deepseek-chat",
            temperature=0.3,
            max_tokens=512,
        )
        client = create_llm_client(config, api_key="ds-key")
        assert isinstance(client, OpenAIClient)
        assert client.model == "deepseek-chat"
        assert client.api_key == "ds-key"
        assert client.temperature == pytest.approx(0.3)
        assert client.max_tokens == 512

    @allure.story("supports_structured_output")
    @allure.title("create_llm_client forwards supports_structured_output=False to AnthropicClient")
    def test_anthropic_supports_structured_output_forwarded(self, _sdk_env: None) -> None:
        config = ModelConfig(
            provider="anthropic",
            model_id="claude-sonnet-4-20250514",
            supports_structured_output=False,
        )
        client = create_llm_client(config)
        assert isinstance(client, AnthropicClient)
        assert client.supports_structured_output is False


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("LLM provider factory")
@allure.story("Client cache")
class TestClientCache:
    @allure.title("create_llm_client reuses one client per (config, api_key)")
    def test_same_key_returns_same_client(self, _sdk_env: None) -> None:
        config = ModelConfig(provider="openai", model_id="gpt-4")
        assert create_llm_client(config, "k1") is create_llm_client(config, "k1")

    @allure.title("create_llm_client builds separate clients for a different api_key or config")
    def test_different_key_or_config_returns_new_client(self, _sdk_env: None) -> None:
        config = ModelConfig(provider="openai", model_id="gpt-4")
        client = create_llm_client(config, "k1")
        assert create_llm_client(config, "k2") is not client
        assert create_llm_client(ModelConfig(provider="openai", model_id="gpt-4", temperature=0.1), "k1") is not client

    @allure.title("create_llm_client does not share a client across event loops")
    def test_different_event_loop_returns_new_client(self, _sdk_env: None) -> None:
        config = ModelConfig(provider="openai", model_id="gpt-4")
        assert asyncio.run(_build_in_loop(config)) is not asyncio.run(_build_in_loop(config))


@allure.epic("LLM")
@allure.feature("Retry")
@allure.story("Retry on 429")
@allure.title("Anthropic call_with_retry retries 429 and records the retry metric")
@pytest.mark.asyncio
async def test_anthropic_retries_rate_limit_and_records_metric() -> None:
    request = httpx.Request("POST", "https://api.anthropic.com/v1/messages")
    rate_limited = RateLimitError("slow down", response=httpx.Response(429, request=request), body=None)
    create = AsyncMock(side_effect=[rate_limited, "ok"])
    _reliability_metrics.reset_counters()

    with patch("llm.retry.asyncio.sleep", new=AsyncMock()):
        assert await _call_with_retry(create) == "ok"

    assert _reliability_metrics.snapshot_counters()[("anthropic_client", "validation_retry")] == 1


def _make_repo(overrides: dict) -> AsyncMock:
    repo = AsyncMock()
    repo.settings.get_model_overrides.return_value = overrides
    return repo


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("Model overrides")
@allure.story("load_role_overrides")
@allure.title("Empty DB produces an empty override mapping")
@pytest.mark.asyncio
async def test_empty_returns_empty() -> None:
    result = await load_role_overrides(_make_repo({}))
    assert result == {}


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("Model overrides")
@allure.story("load_role_overrides")
@allure.title("DB rows are wrapped into ModelConfig objects with provider and model_id")
@pytest.mark.asyncio
async def test_wraps_rows_into_model_configs() -> None:
    repo = _make_repo(
        {
            "narrator": ("anthropic", "claude-opus-4-6"),
            "director": ("openrouter", "deepseek/deepseek-chat-v3.1"),
        }
    )

    result = await load_role_overrides(repo)

    assert result["narrator"].provider == "anthropic"
    assert result["narrator"].model_id == "claude-opus-4-6"
    assert result["director"].provider == "openrouter"
    assert result["director"].model_id == "deepseek/deepseek-chat-v3.1"


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("Director routing tools")
class TestActionTools:
    @allure.story("Registered tools")
    @allure.title("ACTION_TOOLS exposes every verb plus clarify, with no duplicates")
    def test_action_tools_registered(self) -> None:
        names = [tool.name for tool in ACTION_TOOLS]
        assert names == ["move", "talk", "examine", "interact", "sleep", "wait", "explore", "other", "clarify"]

    @allure.story("Registered tools")
    @allure.title("Each verb tool's parameter schema includes its action_type literal")
    def test_verb_tool_schemas_include_action_type_literal(self) -> None:
        for tool in ACTION_TOOLS:
            if tool.name == "clarify":
                continue
            properties = tool.parameters_schema.get("properties", {})
            assert "action_type" in properties
            # Literals surface as a one-element enum (or const) in the schema.
            action_type = properties["action_type"]
            enum_vals = action_type.get("enum") or [action_type.get("const")]
            assert len(enum_vals) == 1


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("Director routing tools")
class TestParseToolCall:
    @allure.story("Round-trip")
    @allure.title("parse_tool_call builds a MovePlan from a move tool call")
    def test_parse_move(self) -> None:
        call = ToolCall(
            name="move",
            arguments={
                "action_type": "MOVE",
                "intent": "go to the market",
                "direction": "market",
                "delegate_to": ["narrator"],
                "targets": [],
                "is_aggressive": False,
            },
        )
        result = parse_tool_call(call)
        assert isinstance(result, plan_mod.MovePlan)
        assert result.direction == "market"

    @allure.story("Round-trip")
    @allure.title("parse_tool_call builds a TalkPlan with a contest attached")
    def test_parse_talk_with_contest(self) -> None:
        call = ToolCall(
            name="talk",
            arguments={
                "action_type": "TALK",
                "intent": "persuade the guard",
                "targets": ["guard"],
                "is_aggressive": False,
                "contest": {"type": "persuasion", "target": "guard"},
                "delegate_to": ["actor"],
            },
        )
        result = parse_tool_call(call)
        assert isinstance(result, plan_mod.TalkPlan)
        assert result.contest is not None
        assert result.contest.type == "persuasion"

    @allure.story("Round-trip")
    @allure.title("parse_tool_call builds a ClarificationRequest from a clarify tool call")
    def test_parse_clarify(self) -> None:
        call = ToolCall(
            name="clarify",
            arguments={"question": "Which guard?", "reason": "two guards named Marcus"},
        )
        result = parse_tool_call(call)
        assert isinstance(result, plan_mod.ClarificationRequest)
        assert result.question == "Which guard?"

    @allure.story("Error handling")
    @allure.title("parse_tool_call raises UnknownToolError when the tool name is unregistered")
    def test_unknown_tool_raises(self) -> None:
        with pytest.raises(UnknownToolError):
            parse_tool_call(ToolCall(name="teleport", arguments={}))


class _StubClient(BaseLLMClient):
    """Minimal concrete subclass used to exercise the base constructor."""

    def __init__(self, model: str, **kwargs: Any) -> None:
        super().__init__(model=model, **kwargs)
        self.last_send_kwargs: dict[str, Any] = {}

    async def send_message(
        self,
        messages: list[Message],
        system_prompt: str = "",
        temperature: float | None = None,
        max_tokens: int | None = None,
        output_format: OutputFormat | None = None,
    ) -> LLMResponse:
        self.last_send_kwargs = {
            "messages": messages,
            "system_prompt": system_prompt,
            "temperature": temperature,
            "max_tokens": max_tokens,
            "output_format": output_format,
        }
        return LLMResponse(body="")


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("BaseLLMClient")
class TestBaseLLMClient:
    @allure.story("Constructor")
    @allure.title("BaseLLMClient stores the model and api_key arguments on the instance")
    def test_stores_model_and_api_key(self) -> None:
        client = _StubClient(model="m-1", api_key="sk-abc")
        assert client.model == "m-1"
        assert client.api_key == "sk-abc"

    @allure.story("Constructor")
    @allure.title("BaseLLMClient uses a default temperature of 0.7 and max_tokens of 2048 when not supplied")
    def test_default_temperature_and_max_tokens(self) -> None:
        client = _StubClient(model="m-1")
        assert client.temperature == pytest.approx(0.7)
        assert client.max_tokens == 2048

    @allure.story("Constructor")
    @allure.title("BaseLLMClient accepts explicit temperature and max_tokens overrides")
    def test_overrides_accepted(self) -> None:
        client = _StubClient(model="m-1", temperature=0.25, max_tokens=42)
        assert client.temperature == pytest.approx(0.25)
        assert client.max_tokens == 42

    @allure.story("Constructor")
    @allure.title("BaseLLMClient defaults api_key to None when no argument is passed")
    def test_api_key_default_none(self) -> None:
        client = _StubClient(model="m-1")
        assert client.api_key is None

    @allure.story("Abstract contract")
    @allure.title("BaseLLMClient cannot be instantiated directly because it has abstract methods")
    def test_cannot_instantiate_abstract_base(self) -> None:
        with pytest.raises(TypeError):
            BaseLLMClient(model="m-1")  # type: ignore[abstract]

    @allure.story("Abstract contract")
    @allure.title(
        "BaseLLMClient.send_message accepts an OutputFormat carrying schema and schema_name "
        "for strict structured outputs",
    )
    @pytest.mark.asyncio
    async def test_send_message_signature_accepts_output_format(self) -> None:
        client = _StubClient(model="m-1")
        of = OutputFormat(
            schema={"type": "object", "properties": {}},
            schema_name="WidgetResponse",
        )
        await client.send_message(messages=[], output_format=of)
        captured = client.last_send_kwargs["output_format"]
        assert captured.schema is not None
        assert captured.schema == {"type": "object", "properties": {}}
        assert captured.schema_name == "WidgetResponse"
