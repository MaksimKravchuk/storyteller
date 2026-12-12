"""Tests for llm.openai_client.OpenAIClient — SDK wiring, payload, retry/backoff, streaming, formatting."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

import allure
import httpx
import pytest
from openai import APITimeoutError, BadRequestError, InternalServerError

from cast import _reliability_metrics
from llm import base_client, message
from llm.openai_client import OpenAIClient, _call_with_retry, _sanitize, _StrictSchemaNormalizer
from tests._llm_stubs import OPENAI_CTOR, api_error, install_openai_sdk_mock, openai_response, openai_send, user_msg


pytestmark = [allure.epic("Engine & LLM Infrastructure")]
OutputFormat = base_client.OutputFormat
Tool = message.Tool


def _to_strict_schema(schema: dict, name: str) -> dict:
    """Thin shim so tests can keep using a function-level call."""
    return _StrictSchemaNormalizer.wrap(schema, name)


_MODEL = "gpt-4"
_JSON_MODE_TYPE = "json_object"
_SLEEP = "llm.retry.asyncio.sleep"


@allure.feature("OpenAI client")
class TestOpenAIClient:
    @allure.story("Constructor")
    @allure.title("OpenAIClient instantiates AsyncOpenAI with the supplied api_key on construction")
    def test_constructor_wires_sdk(self) -> None:
        sdk_class, _ = install_openai_sdk_mock()
        with patch(OPENAI_CTOR, sdk_class):
            client = OpenAIClient(model=_MODEL, api_key="sk-xyz")
        sdk_class.assert_called_once_with(api_key="sk-xyz", timeout=120, max_retries=0)
        assert client.model == _MODEL

    @allure.story("send_message")
    @allure.title("OpenAIClient.send_message builds a chat completion payload with model, messages, and token cap")
    @pytest.mark.asyncio
    async def test_send_message_payload(self) -> None:
        result, create_mock = await openai_send(system_prompt="sys")

        kwargs = create_mock.call_args.kwargs
        assert kwargs["model"] == _MODEL
        assert kwargs["temperature"] == pytest.approx(0.7)
        assert kwargs["max_completion_tokens"] == 2048
        assert kwargs["messages"][0] == {"role": "system", "content": "sys"}
        assert kwargs["messages"][1] == {"role": "user", "content": "hi"}
        assert "response_format" not in kwargs
        assert result.body == "hello"
        assert result.usage == {"prompt_tokens": 11, "completion_tokens": 3}
        assert result.model == _MODEL

    @allure.story("send_message")
    @allure.title("OpenAIClient.send_message forwards temperature and max_tokens overrides to the SDK call")
    @pytest.mark.asyncio
    async def test_send_message_overrides(self) -> None:
        _, create_mock = await openai_send(temperature=0.25, max_tokens=64)
        kwargs = create_mock.call_args.kwargs
        assert kwargs["temperature"] == pytest.approx(0.25)
        assert kwargs["max_completion_tokens"] == 64

    @allure.story("send_message")
    @allure.title("OpenAIClient.send_message passes response_format when the caller requests JSON mode")
    @pytest.mark.asyncio
    async def test_send_message_response_format(self) -> None:
        _, create_mock = await openai_send(output_format=OutputFormat(response_format={"type": _JSON_MODE_TYPE}))
        assert create_mock.call_args.kwargs["response_format"] == {"type": _JSON_MODE_TYPE}

    @allure.story("Strict structured outputs")
    @allure.title(
        "OpenAIClient.send_message wraps a strict OutputFormat schema into the response_format "
        "envelope and names it after the supplied schema_name",
    )
    @pytest.mark.asyncio
    async def test_send_message_json_schema_wraps_response_format(self) -> None:
        widget_schema = {
            "type": "object",
            "properties": {
                "count": {"type": "integer"},
                "label": {"type": "string", "default": "x"},
            },
            "required": ["count"],
        }
        _, create_mock = await openai_send(
            output_format=OutputFormat(schema=widget_schema, schema_name="WidgetResponse"),
        )
        wrapped = create_mock.call_args.kwargs["response_format"]
        assert wrapped["type"] == "json_schema"
        assert wrapped["json_schema"]["name"] == "WidgetResponse"
        assert wrapped["json_schema"]["strict"] is True
        normalized = wrapped["json_schema"]["schema"]
        assert normalized["additionalProperties"] is False
        assert normalized["required"] == ["count", "label"]
        assert "default" not in normalized["properties"]["label"]

    @allure.story("Strict structured outputs")
    @allure.title(
        "OpenAIClient.send_message prefers a strict schema over response_format when both are set on the OutputFormat",
    )
    @pytest.mark.asyncio
    async def test_send_message_json_schema_overrides_response_format(self) -> None:
        _, create_mock = await openai_send(
            output_format=OutputFormat(
                response_format={"type": _JSON_MODE_TYPE},
                schema={"type": "object", "properties": {"x": {"type": "string"}}},
                schema_name="Widget",
            ),
        )
        assert create_mock.call_args.kwargs["response_format"]["type"] == "json_schema"

    @allure.story("Strict structured outputs")
    @allure.title("OpenAIClient.send_message defaults the schema name to 'Response' when schema_name is omitted")
    @pytest.mark.asyncio
    async def test_send_message_json_schema_defaults_name(self) -> None:
        _, create_mock = await openai_send(output_format=OutputFormat(schema={"type": "object", "properties": {}}))
        wrapped = create_mock.call_args.kwargs["response_format"]
        assert wrapped["json_schema"]["name"] == "Response"

    @allure.story("Tool calls")
    @allure.title("OpenAIClient.send_message serialises tools into the chat completion payload")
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
        _, create_mock = await openai_send(output_format=OutputFormat(tools=(tool,), tool_choice="required"))
        kwargs = create_mock.call_args.kwargs
        assert kwargs["tool_choice"] == "required"
        wire_tools = kwargs["tools"]
        assert len(wire_tools) == 1
        wire_tool = wire_tools[0]
        assert wire_tool["type"] == "function"
        assert wire_tool["function"]["name"] == "move"
        assert wire_tool["function"]["strict"] is True
        # Strict-validator normalisation must have been applied to parameters.
        assert wire_tool["function"]["parameters"]["additionalProperties"] is False

    @allure.story("Tool calls")
    @allure.title("OpenAIClient.send_message maps a tool name in tool_choice to the OpenAI dict shape")
    @pytest.mark.asyncio
    async def test_tool_choice_by_name(self) -> None:
        tool = Tool(
            name="talk",
            description="Player talks.",
            parameters_schema={"type": "object", "properties": {}},
        )
        _, create_mock = await openai_send(output_format=OutputFormat(tools=(tool,), tool_choice="talk"))
        assert create_mock.call_args.kwargs["tool_choice"] == {
            "type": "function",
            "function": {"name": "talk"},
        }

    @allure.story("Tool calls")
    @allure.title("OpenAIClient.send_message parses tool_calls from the response, decoding JSON arguments")
    @pytest.mark.asyncio
    async def test_send_message_parses_tool_calls(self) -> None:
        tool_call_obj = SimpleNamespace(
            id="call_123",
            function=SimpleNamespace(
                name="move",
                arguments='{"direction": "north"}',
            ),
        )
        response = SimpleNamespace(
            choices=[
                SimpleNamespace(
                    message=SimpleNamespace(content=None, tool_calls=[tool_call_obj]),
                ),
            ],
            usage=SimpleNamespace(prompt_tokens=3, completion_tokens=2),
            model=_MODEL,
        )
        result, _ = await openai_send(response=response)
        assert len(result.tool_calls) == 1
        parsed = result.tool_calls[0]
        assert parsed.name == "move"
        assert parsed.arguments == {"direction": "north"}
        assert parsed.call_id == "call_123"

    @allure.story("send_message")
    @allure.title("OpenAIClient.send_message returns an empty body and zeroed usage when the SDK response is blank")
    @pytest.mark.asyncio
    async def test_send_message_empty_response(self) -> None:
        blank = SimpleNamespace(
            choices=[SimpleNamespace(message=SimpleNamespace(content=None))],
            usage=None,
            model=_MODEL,
        )
        result, _ = await openai_send(response=blank, messages=[user_msg("x")])
        assert result.body == ""
        assert result.usage == {"prompt_tokens": 0, "completion_tokens": 0}

    @allure.story("Message formatting")
    @allure.title("OpenAIClient._format_messages omits the system role when the system_prompt is empty")
    def test_format_messages_omits_empty_system(self) -> None:
        sdk_class, _ = install_openai_sdk_mock()
        with patch(OPENAI_CTOR, sdk_class):
            client = OpenAIClient(model=_MODEL, api_key="k")
            formatted = client._format_messages([user_msg()], system_prompt="")
        assert formatted == [{"role": "user", "content": "hi"}]

    @allure.story("Message formatting")
    @allure.title("OpenAIClient._format_messages sanitizes message bodies so null bytes do not reach the SDK")
    def test_format_messages_sanitizes_bodies(self) -> None:
        sdk_class, _ = install_openai_sdk_mock()
        with patch(OPENAI_CTOR, sdk_class):
            client = OpenAIClient(model=_MODEL, api_key="k")
            formatted = client._format_messages(
                [user_msg("hel\x00lo")],
                system_prompt="sy\x00s",
            )
        assert formatted[0] == {"role": "system", "content": "sys"}
        assert formatted[1] == {"role": "user", "content": "hello"}

    @allure.story("send_message")
    @allure.title("OpenAIClient.send_message logs the API error body and re-raises on a 400 Bad Request")
    @pytest.mark.asyncio
    async def test_send_message_api_error_is_logged_and_reraised(self) -> None:
        """A 400 Bad Request must be logged with the OpenAI error body, then re-raised.

        Regression test for the debuggability gap where an ``httpx.HTTPStatusError``
        was bubbling up to the caller without the OpenAI error message in the logs.
        """
        from loguru import logger

        error_body = {
            "error": {
                "message": "response_format of type 'json_object' is not supported with this model",
                "type": "invalid_request_error",
            },
        }
        fake_response = httpx.Response(
            status_code=400,
            request=httpx.Request("POST", "https://api.openai.com/v1/chat/completions"),
        )
        bad_request = BadRequestError(
            message="400 Bad Request",
            response=fake_response,
            body=error_body,
        )
        sdk_class, _ = install_openai_sdk_mock(side_effect=bad_request)

        captured: list[str] = []
        sink_id = logger.add(lambda record: captured.append(str(record)), level="ERROR")
        try:
            with patch(OPENAI_CTOR, sdk_class):
                client = OpenAIClient(model=_MODEL, api_key="k")
                with pytest.raises(BadRequestError):
                    await client.send_message(
                        messages=[user_msg("trigger 400")],
                        system_prompt="director system prompt",
                        output_format=OutputFormat(response_format={"type": _JSON_MODE_TYPE}),
                    )
        finally:
            logger.remove(sink_id)

        assert any("OpenAI API error" in entry for entry in captured)
        assert any(_MODEL in entry for entry in captured)
        assert any("json_object" in entry for entry in captured)


@allure.feature("OpenAI client — retry/backoff")
@allure.story("Retry on 5xx")
@pytest.mark.asyncio
class TestOpenAIClientRetry:
    @allure.title("OpenAIClient.send_message retries on OpenAI 5xx and returns the eventual success")
    async def test_send_message_retries_5xx_then_succeeds(self) -> None:
        sdk_class, create_mock = install_openai_sdk_mock(
            side_effect=[api_error(InternalServerError, 503), api_error(InternalServerError, 503), openai_response()],
        )
        with (
            patch(OPENAI_CTOR, sdk_class),
            patch(_SLEEP, new=AsyncMock()) as sleep_mock,
        ):
            _reliability_metrics.reset_counters()
            client = OpenAIClient(model=_MODEL, api_key="k")
            result = await client.send_message(messages=[user_msg()])
        assert create_mock.await_count == 3
        assert result.body == "hello"
        # Backoff schedule: 2.0s, 4.0s
        assert [call.args[0] for call in sleep_mock.await_args_list] == [
            pytest.approx(2.0),
            pytest.approx(4.0),
        ]
        counters = _reliability_metrics.snapshot_counters()
        assert counters.get(("openai_client", "validation_retry"), 0) == 2

    @allure.title("OpenAIClient.send_message stops retrying after _RETRY_MAX_ATTEMPTS and raises the last 5xx")
    async def test_send_message_5xx_exhausts_retries(self) -> None:
        final_error = api_error(InternalServerError, 503, "final")
        sdk_class, create_mock = install_openai_sdk_mock(
            side_effect=[api_error(InternalServerError, 503), api_error(InternalServerError, 503), final_error],
        )
        with (
            patch(OPENAI_CTOR, sdk_class),
            patch(_SLEEP, new=AsyncMock()),
        ):
            client = OpenAIClient(model=_MODEL, api_key="k")
            with pytest.raises(InternalServerError) as exc_info:
                await client.send_message(messages=[user_msg()])
        assert create_mock.await_count == 3
        assert exc_info.value is final_error

    @allure.title("_call_with_retry does not retry 4xx errors and propagates them on the first attempt")
    async def test_call_with_retry_does_not_retry_4xx(self) -> None:
        create = AsyncMock(side_effect=api_error(BadRequestError, 400, "bad request"))
        sleep_mock = AsyncMock()
        with patch(_SLEEP, new=sleep_mock):
            with pytest.raises(BadRequestError):
                await _call_with_retry(create)
        assert create.await_count == 1
        sleep_mock.assert_not_awaited()

    @allure.title("_call_with_retry retries on APITimeoutError (transient network error) with backoff")
    async def test_call_with_retry_retries_on_timeout(self) -> None:
        request = httpx.Request("POST", "https://api.openai.com/v1/chat/completions")
        timeouts = [APITimeoutError(request=request), APITimeoutError(request=request)]
        create = AsyncMock(side_effect=[*timeouts, openai_response()])
        with patch(_SLEEP, new=AsyncMock()) as sleep_mock:
            result = await _call_with_retry(create)
        assert create.await_count == 3
        assert result.choices[0].message.content == "hello"
        assert [call.args[0] for call in sleep_mock.await_args_list] == [
            pytest.approx(2.0),
            pytest.approx(4.0),
        ]


@allure.feature("OpenAI client — strict schema normalizer")
class TestToStrictSchema:
    @allure.story("Object normalization")
    @allure.title(
        "_to_strict_schema sets additionalProperties=false and lists every property as required",
    )
    def test_object_node_is_normalized(self) -> None:
        schema = {
            "type": "object",
            "properties": {"a": {"type": "string"}, "b": {"type": "integer"}},
            "required": ["a"],
        }
        wrapped = _to_strict_schema(schema, "Widget")
        normalized = wrapped["json_schema"]["schema"]
        assert normalized["additionalProperties"] is False
        assert normalized["required"] == ["a", "b"]

    @allure.story("Defaults")
    @allure.title("_to_strict_schema strips default keys from every nested property")
    def test_defaults_are_stripped(self) -> None:
        schema = {
            "type": "object",
            "properties": {
                "scope": {"type": "string", "default": "remote", "enum": ["local", "remote"]},
                "label": {"type": "string", "default": ""},
            },
        }
        normalized = _to_strict_schema(schema, "Widget")["json_schema"]["schema"]
        assert "default" not in normalized["properties"]["scope"]
        assert "default" not in normalized["properties"]["label"]

    @allure.story("Recursion")
    @allure.title("_to_strict_schema recurses into array items, $defs, and anyOf composites")
    def test_recurses_into_items_defs_and_anyof(self) -> None:
        schema = {
            "type": "object",
            "properties": {
                "items": {
                    "type": "array",
                    "items": {
                        "type": "object",
                        "properties": {"name": {"type": "string", "default": "x"}},
                    },
                },
                "either": {
                    "anyOf": [
                        {"type": "object", "properties": {"k": {"type": "integer"}}},
                        {"type": "null"},
                    ],
                },
            },
            "$defs": {
                "Nested": {
                    "type": "object",
                    "properties": {"x": {"type": "string", "default": "y"}},
                },
            },
        }
        normalized = _to_strict_schema(schema, "Widget")["json_schema"]["schema"]
        item = normalized["properties"]["items"]["items"]
        assert item["additionalProperties"] is False
        assert item["required"] == ["name"]
        assert "default" not in item["properties"]["name"]
        either_obj = normalized["properties"]["either"]["anyOf"][0]
        assert either_obj["additionalProperties"] is False
        nested = normalized["$defs"]["Nested"]
        assert nested["additionalProperties"] is False
        assert nested["required"] == ["x"]
        assert "default" not in nested["properties"]["x"]

    @allure.story("Caller isolation")
    @allure.title("_to_strict_schema does not mutate the caller's schema dict")
    def test_caller_schema_is_not_mutated(self) -> None:
        property_a: dict[str, object] = {"type": "string", "default": "x"}
        schema: dict[str, object] = {
            "type": "object",
            "properties": {"a": property_a},
            "required": ["a"],
        }
        _to_strict_schema(schema, "Widget")
        assert "additionalProperties" not in schema
        assert property_a["default"] == "x"


@allure.feature("OpenAI client sanitization")
@allure.story("Control character stripping")
@allure.title(
    "_sanitize strips null bytes, C0 control characters, and DEL while preserving text, tabs, newlines, and Unicode"
)
@pytest.mark.parametrize(
    "input_text, expected",
    [
        # Null byte stripped
        ("hello\x00world", "helloworld"),
        # Only null bytes
        ("\x00\x00", ""),
        # Null byte at start/end
        ("\x00hello\x00", "hello"),
        # Normal text unchanged
        ("hello world", "hello world"),
        # Tab, newline, CR preserved
        ("line1\nline2\ttab\rcarriage", "line1\nline2\ttab\rcarriage"),
        # Other C0 control characters stripped (BEL, BS, VT, FF, ESC, etc.)
        ("a\x07\x08\x0b\x0c\x1b\x1fz", "az"),
        # DEL (0x7F) stripped
        ("abc\x7fdef", "abcdef"),
        # Unicode non-ASCII preserved
        ("Привет мир 🌍", "Привет мир 🌍"),
        # Empty string
        ("", ""),
    ],
)
def test_sanitize(input_text: str, expected: str) -> None:
    assert _sanitize(input_text) == expected


@allure.feature("OpenAI client sanitization")
@allure.story("Control character stripping")
@allure.title("_sanitize replaces a lone UTF-16 surrogate with three U+FFFD replacement characters")
def test_sanitize_lone_surrogate() -> None:
    assert _sanitize("test\x00\ud800end") == "test\ufffd\ufffd\ufffdend"
