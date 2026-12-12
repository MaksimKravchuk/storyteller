"""Tests for llm.anthropic_client.AnthropicClient — SDK wiring, blocks, streaming, roles."""

from __future__ import annotations

from typing import Annotated, Any
from unittest.mock import AsyncMock, patch

import allure
import pytest
from anthropic import BadRequestError, InternalServerError
from pydantic import BaseModel, Field

from llm import message as msg
from llm._anthropic_schema import harden_anthropic_schema
from llm.anthropic_client import AnthropicClient, _call_with_retry
from llm.base_client import OutputFormat
from tests._llm_stubs import (
    ANTHROPIC_CTOR,
    anthropic_response,
    anthropic_send,
    api_error,
    install_anthropic_sdk_mock,
    text_block,
    tool_block,
    user_msg,
)


pytestmark = [allure.epic("Engine & LLM Infrastructure"), allure.feature("Anthropic client")]

Tool = msg.Tool
_MODEL = "claude-sonnet-4-20250514"
_SLEEP = "llm.retry.asyncio.sleep"
_WIDGET = OutputFormat(schema={"type": "object", "properties": {}}, schema_name="Widget")


def _server_error(message: str = "Grammar compilation is temporarily unavailable.") -> InternalServerError:
    return api_error(InternalServerError, 503, message)


class TestAnthropicClient:
    @allure.story("Constructor")
    @allure.title("AnthropicClient instantiates AsyncAnthropic with the supplied api_key on construction")
    def test_constructor_wires_sdk(self) -> None:
        sdk_class, _ = install_anthropic_sdk_mock()
        with patch(ANTHROPIC_CTOR, sdk_class):
            client = AnthropicClient(model=_MODEL, api_key="ak-xyz")
        sdk_class.assert_called_once_with(api_key="ak-xyz", timeout=120, max_retries=0)
        assert client.model == _MODEL

    @allure.story("send_message")
    @allure.title("AnthropicClient.send_message concatenates text blocks and ignores non-text content blocks")
    @pytest.mark.asyncio
    async def test_send_message_text_block_concatenation(self) -> None:
        response = anthropic_response(
            blocks=[text_block("Hello, "), tool_block(), text_block("world!")],
        )
        result, create_mock = await anthropic_send(system_prompt="you are helpful", response=response)
        kwargs = create_mock.call_args.kwargs
        assert kwargs["model"] == _MODEL
        assert kwargs["system"] == "you are helpful"
        assert kwargs["temperature"] == pytest.approx(0.7)
        assert kwargs["max_tokens"] == 2048
        assert result.body == "Hello, world!"
        assert result.usage == {"prompt_tokens": 7, "completion_tokens": 2}
        assert result.model == _MODEL

    @allure.story("Tool calls")
    @allure.title("AnthropicClient.send_message serialises tools into the messages.create payload")
    @pytest.mark.asyncio
    async def test_send_message_serialises_tools(self) -> None:
        tool = Tool(
            name="move",
            description="Player moves.",
            parameters_schema={
                "type": "object",
                "properties": {"direction": {"type": "string"}},
            },
        )
        _, create_mock = await anthropic_send(output_format=OutputFormat(tools=(tool,), tool_choice="required"))
        kwargs = create_mock.call_args.kwargs
        assert kwargs["tool_choice"] == {"type": "any"}
        wire_tools = kwargs["tools"]
        assert len(wire_tools) == 1
        wire_tool = wire_tools[0]
        assert wire_tool["name"] == "move"
        direction_schema = wire_tool["input_schema"]["properties"]["direction"]
        assert direction_schema["type"] == "string"

    @allure.story("Tool calls")
    @allure.title("AnthropicClient.send_message maps a tool name in tool_choice to the Anthropic dict shape")
    @pytest.mark.asyncio
    async def test_tool_choice_by_name(self) -> None:
        tool = Tool(name="talk", description="Player talks.", parameters_schema={"type": "object"})
        _, create_mock = await anthropic_send(output_format=OutputFormat(tools=(tool,), tool_choice="talk"))
        assert create_mock.call_args.kwargs["tool_choice"] == {"type": "tool", "name": "talk"}

    @allure.story("Tool calls")
    @allure.title("AnthropicClient.send_message parses tool_use blocks into ToolCall objects")
    @pytest.mark.asyncio
    async def test_send_message_parses_tool_calls(self) -> None:
        response = anthropic_response(
            blocks=[
                text_block("prelude"),
                tool_block(name="move", tool_input={"direction": "north"}, block_id="toolu_42"),
            ],
        )
        result, _ = await anthropic_send(response=response)
        assert len(result.tool_calls) == 1
        parsed = result.tool_calls[0]
        assert parsed.name == "move"
        assert parsed.arguments == {"direction": "north"}
        assert parsed.call_id == "toolu_42"

    @allure.story("send_message")
    @allure.title("AnthropicClient.send_message omits the system kwarg when the system_prompt is empty")
    @pytest.mark.asyncio
    async def test_send_message_no_system(self) -> None:
        _, create_mock = await anthropic_send()
        assert "system" not in create_mock.call_args.kwargs

    @allure.story("send_message")
    @allure.title("AnthropicClient.send_message forwards temperature and max_tokens overrides to the SDK call")
    @pytest.mark.asyncio
    async def test_send_message_overrides(self) -> None:
        _, create_mock = await anthropic_send(temperature=0.25, max_tokens=128)
        kwargs = create_mock.call_args.kwargs
        assert kwargs["temperature"] == pytest.approx(0.25)
        assert kwargs["max_tokens"] == 128

    @allure.story("Strict structured outputs")
    @allure.title(
        "AnthropicClient.send_message routes through beta.messages.create with output_format "
        "when a json_schema is supplied",
    )
    @pytest.mark.asyncio
    async def test_send_message_json_schema_uses_beta_endpoint(self) -> None:
        widget_schema = {"type": "object", "properties": {"x": {"type": "string"}}}
        _, beta_create = await anthropic_send(
            output_format=OutputFormat(schema=widget_schema, schema_name="Widget"), beta=True
        )
        kwargs = beta_create.call_args.kwargs
        wired_schema = kwargs["output_format"]["schema"]
        assert kwargs["output_format"]["type"] == "json_schema"
        assert wired_schema["additionalProperties"] is False
        assert wired_schema["properties"] == widget_schema["properties"]
        assert kwargs["model"] == _MODEL

    @allure.story("Strict structured outputs")
    @allure.title(
        "AnthropicClient.send_message stamps additionalProperties: false on nested object schemas "
        "without mutating the caller's dict",
    )
    @pytest.mark.asyncio
    async def test_send_message_json_schema_hardens_nested_objects(self) -> None:
        nested_node: dict[str, Any] = {"type": "object", "properties": {"k": {"type": "string"}}}
        original_schema: dict[str, Any] = {
            "type": "object",
            "properties": {
                "nested": nested_node,
                "items": {"type": "array", "items": {"type": "object", "properties": {}}},
            },
            "$defs": {
                "Inner": {"type": "object", "properties": {"x": {"type": "integer"}}},
            },
        }
        _, beta_create = await anthropic_send(
            output_format=OutputFormat(schema=original_schema, schema_name="Nested"), beta=True
        )
        wired_schema = beta_create.call_args.kwargs["output_format"]["schema"]
        assert wired_schema["additionalProperties"] is False
        assert wired_schema["properties"]["nested"]["additionalProperties"] is False
        assert wired_schema["properties"]["items"]["items"]["additionalProperties"] is False
        assert wired_schema["$defs"]["Inner"]["additionalProperties"] is False
        # Caller's dicts must remain untouched.
        assert "additionalProperties" not in original_schema
        assert "additionalProperties" not in nested_node

    @allure.story("Strict structured outputs")
    @allure.title(
        "AnthropicClient.send_message strips minimum/maximum from integer schema nodes "
        "(Anthropic beta rejects them with invalid_request_error)",
    )
    @pytest.mark.asyncio
    async def test_send_message_json_schema_strips_integer_range(self) -> None:
        integer_node: dict[str, Any] = {
            "type": "integer",
            "minimum": 0,
            "maximum": 10,
            "exclusiveMinimum": -1,
            "exclusiveMaximum": 11,
        }
        original_schema: dict[str, Any] = {
            "type": "object",
            "properties": {"score": integer_node},
        }
        _, beta_create = await anthropic_send(
            output_format=OutputFormat(schema=original_schema, schema_name="Scored"), beta=True
        )
        wired_schema = beta_create.call_args.kwargs["output_format"]["schema"]
        assert wired_schema["properties"]["score"] == {"type": "integer"}
        assert integer_node["minimum"] == 0
        assert integer_node["maximum"] == 10

    @allure.story("Strict structured outputs")
    @allure.title(
        "AnthropicClient.send_message translates 'Schema is too complex' 400 into "
        "NotImplementedError and quarantines the schema for subsequent calls",
    )
    @pytest.mark.asyncio
    async def test_send_message_schema_too_complex_falls_back(self) -> None:
        too_complex = api_error(
            BadRequestError,
            400,
            "Error code: 400 - {'type': 'error', 'error': {'type': 'invalid_request_error', "
            "'message': 'Schema is too complex.'}}",
        )
        sdk_class, beta_create = install_anthropic_sdk_mock(side_effect=too_complex, beta=True)
        with patch(ANTHROPIC_CTOR, sdk_class):
            client = AnthropicClient(model=_MODEL, api_key="k")
            schema = {"type": "object", "properties": {"x": {"type": "string"}}}
            with pytest.raises(NotImplementedError, match="too complex"):
                await client.send_message(
                    messages=[user_msg()],
                    output_format=OutputFormat(schema=schema, schema_name="BigSchema"),
                )
            # Second call with the same schema_name skips the strict path
            # entirely — no second beta roundtrip.
            beta_create.reset_mock()
            with pytest.raises(NotImplementedError, match="previously rejected"):
                await client.send_message(
                    messages=[user_msg()],
                    output_format=OutputFormat(schema=schema, schema_name="BigSchema"),
                )
            beta_create.assert_not_called()

    @allure.story("Strict structured outputs")
    @allure.title(
        "AnthropicClient.send_message lets non-complexity 400s propagate as BadRequestError "
        "so genuine API failures are not silently downgraded",
    )
    @pytest.mark.asyncio
    async def test_send_message_other_400_propagates(self) -> None:
        with pytest.raises(BadRequestError):
            await anthropic_send(beta=True, side_effect=api_error(BadRequestError, 400), output_format=_WIDGET)

    @allure.story("Strict structured outputs")
    @allure.title(
        "AnthropicClient.send_message strips noise metadata (title/description/default/examples) "
        "to keep below the beta complexity budget while preserving property names that collide with those keys",
    )
    @pytest.mark.asyncio
    async def test_send_message_json_schema_strips_noise_keys(self) -> None:
        original_schema: dict[str, Any] = {
            "title": "Goal",
            "description": "Top-level description",
            "type": "object",
            "properties": {
                # ``description`` here is a property name, not metadata — must survive.
                "description": {"type": "string", "title": "Goal description"},
                "kind": {"type": "string", "default": "kill", "examples": ["kill", "flee"]},
            },
        }
        _, beta_create = await anthropic_send(
            output_format=OutputFormat(schema=original_schema, schema_name="Goal"), beta=True
        )
        wired_schema = beta_create.call_args.kwargs["output_format"]["schema"]
        assert "title" not in wired_schema
        assert "description" not in wired_schema  # top-level metadata stripped
        assert "description" in wired_schema["properties"]  # property name kept
        assert wired_schema["properties"]["description"] == {"type": "string"}
        assert wired_schema["properties"]["kind"] == {"type": "string"}

    @allure.story("Retry on 5xx")
    @allure.title(
        "AnthropicClient.send_message retries beta endpoint on Anthropic 5xx and returns the eventual success"
    )
    @pytest.mark.asyncio
    async def test_send_message_retries_5xx_then_succeeds(self) -> None:
        with patch(_SLEEP, new=AsyncMock()) as sleep_mock:
            result, beta_create = await anthropic_send(
                beta=True,
                side_effect=[_server_error(), _server_error(), anthropic_response()],
                output_format=_WIDGET,
            )
        assert beta_create.await_count == 3
        assert result.body == "hello"
        # Backoff schedule: 2.0s, 4.0s
        assert [call.args[0] for call in sleep_mock.await_args_list] == [pytest.approx(2.0), pytest.approx(4.0)]

    @allure.story("Retry on 5xx")
    @allure.title("AnthropicClient.send_message stops retrying after _RETRY_MAX_ATTEMPTS and raises the last 5xx")
    @pytest.mark.asyncio
    async def test_send_message_5xx_exhausts_retries(self) -> None:
        final_error = _server_error("final")
        sdk_class, beta_create = install_anthropic_sdk_mock(
            side_effect=[_server_error(), _server_error(), final_error],
            beta=True,
        )
        with patch(ANTHROPIC_CTOR, sdk_class), patch(_SLEEP, new=AsyncMock()):
            client = AnthropicClient(model=_MODEL, api_key="k")
            with pytest.raises(InternalServerError) as exc_info:
                await client.send_message(messages=[user_msg()], output_format=_WIDGET)
        assert beta_create.await_count == 3
        assert exc_info.value is final_error

    @allure.story("Retry on 5xx")
    @allure.title("_call_with_retry does not retry 4xx errors and propagates them on the first attempt")
    @pytest.mark.asyncio
    async def test_call_with_retry_does_not_retry_4xx(self) -> None:
        create = AsyncMock(side_effect=api_error(BadRequestError, 400))
        sleep_mock = AsyncMock()
        with patch(_SLEEP, new=sleep_mock):
            with pytest.raises(BadRequestError):
                await _call_with_retry(create)
        assert create.await_count == 1
        sleep_mock.assert_not_awaited()

    @allure.story("Strict structured outputs")
    @allure.title("AnthropicClient.send_message preserves an explicit additionalProperties: true setting")
    @pytest.mark.asyncio
    async def test_send_message_json_schema_preserves_explicit_additional_properties(self) -> None:
        permissive_schema = {
            "type": "object",
            "properties": {"x": {"type": "string"}},
            "additionalProperties": True,
        }
        _, beta_create = await anthropic_send(
            output_format=OutputFormat(schema=permissive_schema, schema_name="Permissive"), beta=True
        )
        wired_schema = beta_create.call_args.kwargs["output_format"]["schema"]
        assert wired_schema["additionalProperties"] is True

    @allure.story("Strict structured outputs")
    @allure.title(
        "AnthropicClient.send_message raises NotImplementedError immediately "
        "when supports_structured_output is False, without calling the API",
    )
    @pytest.mark.asyncio
    async def test_send_message_json_schema_unsupported_flag_raises_immediately(self) -> None:
        sdk_class, beta_create = install_anthropic_sdk_mock(beta=True)
        with patch(ANTHROPIC_CTOR, sdk_class):
            client = AnthropicClient(model=_MODEL, api_key="k", supports_structured_output=False)
            with pytest.raises(NotImplementedError, match=_MODEL):
                await client.send_message(messages=[user_msg()], output_format=_WIDGET)
        beta_create.assert_not_called()

    @allure.story("Strict structured outputs")
    @allure.title("AnthropicClient.send_message lets beta API errors propagate without translation")
    @pytest.mark.asyncio
    async def test_send_message_json_schema_api_error_propagates_unchanged(self) -> None:
        with pytest.raises(RuntimeError, match="upstream failure"):
            await anthropic_send(beta=True, side_effect=RuntimeError("upstream failure"), output_format=_WIDGET)

    @allure.story("Message formatting")
    @allure.title("AnthropicClient._format_messages maps Role.USER to 'user' and Role.ASSISTANT to 'assistant'")
    def test_format_messages_role_mapping(self) -> None:
        sdk_class, _ = install_anthropic_sdk_mock()
        with patch(ANTHROPIC_CTOR, sdk_class):
            client = AnthropicClient(model=_MODEL, api_key="k")
            formatted = client._format_messages(
                [
                    msg.Message(role=msg.Role.USER, body="u"),
                    msg.Message(role=msg.Role.ASSISTANT, body="a"),
                ],
            )
        assert formatted == [
            {"role": "user", "content": "u"},
            {"role": "assistant", "content": "a"},
        ]

    @allure.story("Message formatting")
    @allure.title("AnthropicClient._format_messages maps Role.SYSTEM to 'assistant' (documented current behavior)")
    def test_format_messages_system_role_maps_to_assistant(self) -> None:
        sdk_class, _ = install_anthropic_sdk_mock()
        with patch(ANTHROPIC_CTOR, sdk_class):
            client = AnthropicClient(model=_MODEL, api_key="k")
            formatted = client._format_messages(
                [msg.Message(role=msg.Role.SYSTEM, body="s")],
            )
        assert formatted == [{"role": "assistant", "content": "s"}]


@allure.story("Sampling and effort")
@allure.title("Opus 5.5 / Sonnet 5.5 requests drop temperature, which they reject, and pin effort to low")
@pytest.mark.parametrize("model", ["claude-opus-5-5", "claude-sonnet-5-5"])
@pytest.mark.asyncio
async def test_reasoning_models_drop_temperature_and_pin_low_effort(model: str) -> None:
    _, create_mock = await anthropic_send(model, temperature=0.2)
    kwargs = create_mock.call_args.kwargs
    assert "temperature" not in kwargs
    assert kwargs["output_config"] == {"effort": "low"}


@allure.story("Sampling and effort")
@allure.title("Haiku 4.5 keeps its temperature and gets no effort setting")
@pytest.mark.asyncio
async def test_haiku_keeps_temperature() -> None:
    _, create_mock = await anthropic_send("claude-haiku-4-5", temperature=0.2)
    kwargs = create_mock.call_args.kwargs
    assert kwargs["temperature"] == pytest.approx(0.2)
    assert "output_config" not in kwargs


class _EnvelopeWithCappedList(BaseModel):
    """Pydantic stand-in for the ActorEnvelope shape that originally tripped the bug.

    ``Field(max_length=...)`` on a ``list[...]`` is the exact construction
    that surfaced ``"For 'array' type, property 'maxItems' is not supported"``
    from Anthropic's beta endpoint.
    """

    names: Annotated[list[str], Field(max_length=8)] = []


@allure.story("Schema hardening")
class TestHardenAnthropicSchema:
    @allure.title("harden_anthropic_schema leaves maxItems intact on non-array nodes")
    def test_preserves_max_items_on_non_array_nodes(self) -> None:
        # Defensive: ``maxItems`` is only forbidden on ``"type": "array"`` —
        # if it ever showed up under a different type the hardener should
        # leave it alone rather than silently rewrite an unrelated schema.
        schema = {"type": "object", "maxItems": 5}

        hardened = harden_anthropic_schema(schema)

        assert hardened["maxItems"] == 5

    @allure.title("Pydantic Field(max_length=...) on a list is normalised so Anthropic accepts the schema")
    def test_pydantic_list_field_with_max_length_is_hardened(self) -> None:
        # Regression: ``ActorEnvelope.revealed_names`` declared
        # ``Field(max_length=8)`` on a list, which pydantic emits as
        # ``"maxItems": 8`` — Anthropic's beta endpoint then 400s with
        # ``"For 'array' type, property 'maxItems' is not supported"``.
        raw = _EnvelopeWithCappedList.model_json_schema()
        assert raw["properties"]["names"]["maxItems"] == 8

        hardened = harden_anthropic_schema(raw)
        assert "maxItems" not in hardened["properties"]["names"]

    @allure.title("harden_anthropic_schema still strips minimum and maximum from integer nodes")
    def test_still_strips_integer_range_keys(self) -> None:
        schema = {"type": "integer", "minimum": 0, "maximum": 10}

        hardened = harden_anthropic_schema(schema)

        assert "minimum" not in hardened
        assert "maximum" not in hardened

    @allure.title("harden_anthropic_schema returns a normalised copy without mutating the caller's dict")
    def test_does_not_mutate_caller_schema(self) -> None:
        schema = {"type": "array", "items": {"type": "string"}, "maxItems": 4}

        harden_anthropic_schema(schema)

        assert schema["maxItems"] == 4


@allure.story("Schema hardening")
@allure.title("Each Anthropic-forbidden array constraint is stripped individually: {array_key}")
@pytest.mark.parametrize("array_key", ["minItems", "maxItems", "uniqueItems"])
def test_each_array_constraint_is_individually_stripped(array_key: str) -> None:
    schema = {"type": "array", "items": {"type": "string"}, array_key: 3}

    hardened = harden_anthropic_schema(schema)

    assert array_key not in hardened
