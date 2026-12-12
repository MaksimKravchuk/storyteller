"""Tests for BasePerformer: execute() stack tracking, logging, call-chain capture, and _send_json fallback.

The strict-mode ``_send_json`` path is covered in ``test_send_json_validation.py``; ``TestSendJson``
forces the prompt-based fallback (the provider raises ``NotImplementedError`` for strict outputs).
"""

from __future__ import annotations

import asyncio
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import allure
import pytest
from pydantic import BaseModel

from cast import base_performer_class as base_performer_class_mod
from llm import call_logger as call_logger_mod, message as message_mod
from tests import (
    base_performer_helpers as base_performer_helpers_mod,
    base_performer_nested as base_performer_nested_mod,
)
from tests._factories import make_mock_llm_client


pytestmark = [allure.epic("Engine & LLM Infrastructure")]

_strip_markdown_fence = base_performer_class_mod._strip_markdown_fence
BasePerformer = base_performer_class_mod.BasePerformer
reset_buffer = call_logger_mod.reset_buffer
EMPTY_PROMPT = base_performer_helpers_mod.EMPTY_PROMPT
OKPerformer = base_performer_helpers_mod.OKPerformer
RaisingPerformer = base_performer_helpers_mod.RaisingPerformer
StackRecorder = base_performer_helpers_mod.StackRecorder
get_stack = base_performer_helpers_mod.get_stack
make_mock = base_performer_helpers_mod.make_mock
ContextCapture = base_performer_nested_mod.ContextCapture
ContextRawCapture = base_performer_nested_mod.ContextRawCapture
OuterCatcher = base_performer_nested_mod.OuterCatcher
OuterDelegator = base_performer_nested_mod.OuterDelegator

agent_stack = call_logger_mod.agent_stack
call_log_buffer = call_logger_mod.call_log_buffer

_INPUT = "input"
_HI = "hi"
_MESSAGE_KEY = "message"
_SEND_METHOD = "_send"
_PROMPT = "prompt"
_CALL_SEQUENCE = "call_sequence"
_captured_stack: list[str] = []


@pytest.fixture(autouse=True)
def _clean_stack():
    _captured_stack.clear()
    reset_buffer()
    yield
    reset_buffer()


@allure.feature("BasePerformer execution")
class TestBasePerformerExecuteBasic:
    @allure.story("Execute wrapper")
    @allure.title("Logging helpers _log_llm_call and _capture_call_log have been moved out of BasePerformer")
    def test_logging_extracted_from_class(self):
        assert not hasattr(BasePerformer, "_log_llm_call")
        assert not hasattr(BasePerformer, "_capture_call_log")

    @allure.story("Execute wrapper")
    @allure.title("BasePerformer.execute returns the value that the subclass's act() returns")
    @pytest.mark.asyncio
    async def test_returns_act_result(self):
        outcome = await OKPerformer("hello").execute(_INPUT)
        assert outcome == "hello"

    @allure.story("Exception safety")
    @allure.title("Exceptions raised inside act() propagate out of execute() unchanged")
    @pytest.mark.asyncio
    async def test_propagates_exception_unchanged(self):
        with pytest.raises(RuntimeError, match="original error"):
            await RaisingPerformer(RuntimeError("original error")).execute(_INPUT)

    @allure.story("Agent stack tracking")
    @allure.title("BasePerformer.execute pushes the subclass name onto the agent stack while act() runs")
    @pytest.mark.asyncio
    async def test_pushes_agent_name_during_act(self):
        performer = StackRecorder(target=_captured_stack)
        await performer.execute(_INPUT)
        assert "StackRecorder" in _captured_stack

    @allure.story("Agent stack tracking")
    @allure.title("BasePerformer.execute pops its agent name off the stack after act() completes")
    @pytest.mark.asyncio
    async def test_pops_agent_name_after_completion(self):
        before = list(get_stack())
        await OKPerformer().execute(_INPUT)
        assert list(get_stack()) == before

    @allure.story("Exception safety")
    @allure.title("BasePerformer.execute pops its agent name off the stack even when act() raises")
    @pytest.mark.asyncio
    async def test_pops_agent_name_when_act_raises(self):
        before = list(get_stack())
        with pytest.raises(ValueError, match="boom"):
            await RaisingPerformer(ValueError("boom")).execute(_INPUT)
        assert list(get_stack()) == before


@allure.feature("BasePerformer execution")
@pytest.mark.asyncio
class TestBasePerformerExecuteNested:
    @allure.story("Nested execution")
    @allure.title("When an outer performer delegates to an inner one, both names appear on the agent stack in order")
    async def test_nested_stack_is_correct(self):
        await OuterDelegator(target=_captured_stack).execute(_INPUT)
        assert "OuterDelegator" in _captured_stack
        assert "StackRecorder" in _captured_stack
        assert _captured_stack.index("OuterDelegator") < _captured_stack.index("StackRecorder")

    @allure.story("Exception safety")
    @allure.title("An outer execute()'s finally block restores the agent stack even if the inner execute() raises")
    async def test_nested_stack_restored_after_inner_raises(self):
        """Outer execute's finally must fire correctly even if inner execute raises."""
        before = list(get_stack())
        await OuterCatcher(llm_client=make_mock(), system_prompt_template=EMPTY_PROMPT).execute(_INPUT)
        assert list(get_stack()) == before

    @allure.story("Context propagation")
    @allure.title("BasePerformer.execute forwards the caller-supplied context dict into act()")
    async def test_context_passed_to_act(self):
        received = {}
        performer = ContextCapture(received=received)
        await performer.execute(_INPUT, context={"key": "value"})
        assert received == {"key": "value"}

    @allure.story("Context propagation")
    @allure.title("BasePerformer.execute defaults the context passed to act() to an empty dict when none is provided")
    async def test_empty_context_is_empty_dict(self):
        ctx_holder = {}
        await ContextRawCapture(holder=ctx_holder).execute("x")
        assert not ctx_holder["ctx"]


class _KeyPayload(BaseModel):
    key: str


class _JsonPerformer(BasePerformer):
    async def act(self, input_data, context):
        return await self._send_json(input_data, response_model=_KeyPayload)


class _AgentB(BasePerformer):
    def __init__(self, llm_client):
        super().__init__(llm_client=llm_client, system_prompt_template=EMPTY_PROMPT)

    async def act(self, input_data: Any, context: dict) -> Any:
        await self._send("hello from B")
        return "done B"


class _AgentAWithChild(BasePerformer):
    """Agent that delegates to a child agent after sending its own message."""

    def __init__(self, llm_client, child):
        super().__init__(llm_client=llm_client, system_prompt_template=EMPTY_PROMPT)
        self.child = child

    async def act(self, input_data, context):
        await self._send("hello from A")
        await self.child.execute(input_data, context)
        return "done A"


class _ParallelAgent(BasePerformer):
    """Agent that makes one sequential call then N parallel calls via asyncio.gather."""

    def __init__(self, llm_client, num_parallel=5):
        super().__init__(llm_client=llm_client, system_prompt_template=EMPTY_PROMPT)
        self._num_parallel = num_parallel

    async def act(self, input_data, context):
        # One sequential call first so the shared buffer is non-empty (truthy).
        await self._send("setup call")
        messages = ["parallel {0}".format(idx) for idx in range(self._num_parallel)]
        coros = [self._send(msg) for msg in messages]
        await asyncio.gather(*coros)
        return "done parallel"


def _init_test_context() -> None:
    """Reset buffer and set test session ID for call-chain tests."""
    reset_buffer()
    call_logger_mod.current_session_id.set("test-session")


def _nested_agents() -> _AgentAWithChild:
    return _AgentAWithChild(llm_client=make_mock_llm_client(), child=_AgentB(llm_client=make_mock_llm_client()))


def _json_performer() -> _JsonPerformer:
    return _JsonPerformer(llm_client=MagicMock(), system_prompt_template=EMPTY_PROMPT)


async def _bad_send(*args, **kwargs):
    raise UnicodeDecodeError("utf-8", b"", 0, 1, "reason")


@pytest.fixture
def _strict_unavailable():
    """Force the prompt-based fallback path by making strict outputs unsupported."""
    with patch("cast.base_performer_class._send_json_strict", new=AsyncMock(side_effect=NotImplementedError)):
        yield


_STRIPPING = allure.story("Markdown fence stripping")
_RECOVERY = allure.story("Markdown fence recovery")
_VALUE_JSON = '{"key": "value"}'
_VAL_JSON = '{"key": "val"}'


@allure.feature("BasePerformer JSON send")
@allure.title("{title}")
@pytest.mark.parametrize(
    ("title", "raw", "expected"),
    [
        pytest.param(
            "_strip_markdown_fence returns bare JSON unchanged",
            _VALUE_JSON,
            _VALUE_JSON,
            marks=_STRIPPING,
            id="bare_json_unchanged",
        ),
        pytest.param(
            "_strip_markdown_fence strips ```json fences",
            "```json\n{0}\n```".format(_VALUE_JSON),
            _VALUE_JSON,
            marks=_STRIPPING,
            id="strips_json_fenced",
        ),
        pytest.param(
            "_strip_markdown_fence strips plain fences without language tag",
            "```\n{0}\n```".format(_VALUE_JSON),
            _VALUE_JSON,
            marks=_STRIPPING,
            id="strips_plain_fence",
        ),
        pytest.param(
            "_strip_markdown_fence strips leading and trailing whitespace",
            "  {0}  ".format(_VALUE_JSON),
            _VALUE_JSON,
            marks=_STRIPPING,
            id="strips_whitespace",
        ),
        pytest.param(
            "_strip_markdown_fence returns prose as-is when no fence is present",
            "not json at all",
            "not json at all",
            marks=_STRIPPING,
            id="prose_returned_as_is",
        ),
        pytest.param(
            "_strip_markdown_fence strips uppercase ```JSON fences without including the tag in the content",
            "```JSON\n{0}\n```".format(_VALUE_JSON),
            _VALUE_JSON,
            marks=_STRIPPING,
            id="strips_uppercase_json_tag",
        ),
        pytest.param(
            "_strip_markdown_fence strips fences even with trailing text after closing ```",
            "```json\n{0}\n```\nNote: here you go.".format(_VALUE_JSON),
            _VALUE_JSON,
            marks=_STRIPPING,
            id="strips_fence_with_trailing_text",
        ),
        pytest.param(
            "_strip_markdown_fence strips a fence with no language specifier",
            "```\n{0}\n```".format(_VAL_JSON),
            _VAL_JSON,
            marks=_RECOVERY,
            id="strips_fence_without_language",
        ),
        pytest.param(
            "_strip_markdown_fence returns stripped original text when the closing fence is absent",
            "  ```json\n{0}\n".format(_VAL_JSON),
            "```json\n{0}".format(_VAL_JSON),
            marks=_RECOVERY,
            id="malformed_unclosed_fence_returns_stripped_original_text",
        ),
        pytest.param(
            "_strip_markdown_fence returns empty string for a fence whose body is all whitespace",
            "```\n   \n```",
            "",
            marks=_RECOVERY,
            id="empty_body_fence_returns_empty_string",
        ),
        pytest.param(
            "_strip_markdown_fence returns plain text unchanged when there is no fence",
            _VAL_JSON,
            _VAL_JSON,
            marks=_RECOVERY,
            id="plain_text_returned_unchanged",
        ),
    ],
)
def test_strip_markdown_fence(title: str, raw: str, expected: str) -> None:
    assert _strip_markdown_fence(raw) == expected


@allure.feature("BasePerformer logging")
@allure.story("Response content rendering")
@allure.title("Tool calls render as '[tool:<name>] <json-args>' lines ahead of any body prose: {body!r}")
@pytest.mark.parametrize(
    ("body", "expected"),
    [
        pytest.param("", '[tool:roll] {"die": "d20"}', id="tool_calls_only"),
        pytest.param("Rolling.", '[tool:roll] {"die": "d20"}\nRolling.', id="tool_calls_with_body"),
    ],
)
def test_render_response_content_with_tool_calls(body: str, expected: str) -> None:
    response = message_mod.LLMResponse(
        body=body, tool_calls=[message_mod.ToolCall(name="roll", arguments={"die": "d20"})]
    )
    assert base_performer_class_mod._render_response_content(response) == expected


@allure.feature("BasePerformer logging")
@pytest.mark.asyncio
class TestExecuteLogging:
    @allure.story("Start/done records")
    @allure.title(
        "BasePerformer.execute emits a 'start' log record and a 'done' record with duration_ms on the happy path"
    )
    async def test_emits_start_and_done_logs(self, loguru_sink):
        await OKPerformer().execute(_INPUT)
        messages = [rec[_MESSAGE_KEY] for rec in loguru_sink]
        has_start = any("| start" in msg and "OKPerformer" in msg for msg in messages)
        done_messages = [msg for msg in messages if "| done" in msg and "OKPerformer" in msg]
        has_done = any("duration_ms=" in msg for msg in done_messages)
        assert has_start
        assert has_done

    @allure.story("Error records")
    @allure.title("BasePerformer.execute emits an ERROR log that captures the exception type, duration, and traceback")
    async def test_error_log_has_exc_type(self, loguru_sink):
        with pytest.raises(ValueError):
            await RaisingPerformer(ValueError("boom")).execute(_INPUT)
        error_records = [rec for rec in loguru_sink if rec["level"].name == "ERROR"]
        assert len(error_records) == 1
        error_message = error_records[0][_MESSAGE_KEY]
        assert "| error" in error_message
        assert "exc_type=ValueError" in error_message
        assert "duration_ms=" in error_message
        assert error_records[0]["exception"] is not None

    @allure.story("JSON warnings")
    @allure.title(
        "BasePerformer._send_json no longer logs warnings on the fallback path when the LLM "
        "returns non-JSON; the call raises ValueError immediately",
    )
    async def test_send_json_decode_failure_raises_without_warnings(self, loguru_sink):
        performer = _json_performer()
        strict_unavailable = AsyncMock(side_effect=NotImplementedError)
        with (
            patch("cast.base_performer_class._send_json_strict", new=strict_unavailable),
            patch.object(performer, "_send", new=AsyncMock(return_value="not json")),
        ):
            with pytest.raises(ValueError, match="non-JSON response on fallback path"):
                await performer._send_json("prompt", retries=1, response_model=_KeyPayload)
        warnings = [rec for rec in loguru_sink if rec["level"].name == "WARNING"]
        assert warnings == []


@allure.feature("Call chain logging")
@pytest.mark.asyncio
class TestCallChainLogging:
    @allure.story("Structured LLM log")
    @allure.title(
        "BasePerformer._send emits a 'LLM |' structured log line tagged with agent, model, and prompt token count"
    )
    async def test_send_emits_llm_structured_log(self, loguru_sink):
        reset_buffer()
        agent = _AgentB(llm_client=make_mock_llm_client())
        await agent.execute(_HI)
        llm_records = [rec for rec in loguru_sink if rec[_MESSAGE_KEY].startswith("LLM |")]
        assert len(llm_records) == 1
        msg = llm_records[0][_MESSAGE_KEY]
        assert "agent=_AgentB" in msg
        assert "model=test-model" in msg
        assert "prompt_tokens=10" in msg

    @allure.story("Structured LLM log")
    @allure.title("BasePerformer._send's LLM log line includes completion_tokens and a duration_ms measurement")
    async def test_send_log_has_completion_tokens(self, loguru_sink):
        reset_buffer()
        agent = _AgentB(llm_client=make_mock_llm_client())
        await agent.execute(_HI)
        llm_records = [rec for rec in loguru_sink if rec[_MESSAGE_KEY].startswith("LLM |")]
        msg = llm_records[0][_MESSAGE_KEY]
        assert "completion_tokens=5" in msg
        assert "duration_ms=" in msg

    @allure.story("Parent agent in nested calls")
    @allure.title("A child agent's 'start' log record names the parent agent it was delegated from")
    async def test_execute_log_parent_in_nested_call(self, loguru_sink):
        reset_buffer()

        await _nested_agents().execute(_HI)
        start_records = [rec for rec in loguru_sink if "| start" in rec[_MESSAGE_KEY]]
        child_start = next(rec for rec in start_records if "_AgentB" in rec[_MESSAGE_KEY])
        assert "parent=_AgentAWithChild" in child_start[_MESSAGE_KEY]


@allure.feature("Call chain tracking")
@pytest.mark.asyncio
class TestExecuteAndParent:
    @allure.story("Execute wrapper")
    @allure.title("The agent stack is empty both before and after a single top-level execute() call")
    async def test_stack_empty_before_and_after(self):
        _init_test_context()
        agent = _AgentB(llm_client=make_mock_llm_client())
        assert agent_stack.get([]) == []
        await agent.execute(_HI)
        assert agent_stack.get([]) == []

    @allure.story("Execute wrapper")
    @allure.title("The agent stack is cleaned up after execute() even when the inner act() raises")
    async def test_stack_cleaned_on_exception(self):
        _init_test_context()
        with pytest.raises(RuntimeError, match="boom"):
            await RaisingPerformer(RuntimeError("boom")).execute(_HI)
        assert agent_stack.get([]) == []

    @allure.story("Parent/sequence capture")
    @allure.title("A top-level agent's LLM call is logged with parent_agent set to None")
    async def test_root_agent_has_no_parent(self):
        _init_test_context()
        await _AgentB(llm_client=make_mock_llm_client()).execute(_HI)
        buf = call_log_buffer.get([])
        assert len(buf) == 1
        assert buf[0]["agent_name"] == "_AgentB"
        assert buf[0]["parent_agent"] is None

    @allure.story("Parent/sequence capture")
    @allure.title("A delegated child agent records its parent agent's name in its call log entry")
    async def test_nested_agent_has_parent(self):
        _init_test_context()
        await _nested_agents().execute(_HI)
        buf = call_log_buffer.get([])
        assert len(buf) == 2
        assert buf[0]["agent_name"] == "_AgentAWithChild"
        assert buf[0]["parent_agent"] is None
        assert buf[1]["agent_name"] == "_AgentB"
        assert buf[1]["parent_agent"] == "_AgentAWithChild"

    @allure.story("Parent/sequence capture")
    @allure.title("Consecutive LLM calls within one turn get monotonically increasing call_sequence numbers")
    async def test_sequence_increments(self):
        _init_test_context()
        await _nested_agents().execute(_HI)
        buf = call_log_buffer.get([])
        assert buf[0][_CALL_SEQUENCE] == 0
        assert buf[1][_CALL_SEQUENCE] == 1

    @allure.story("Parent/sequence capture")
    @allure.title("LLM calls dispatched concurrently via asyncio.gather each receive a unique call_sequence")
    async def test_parallel_calls_get_unique_sequences(self):
        """asyncio.gather'd LLM calls must each get a unique call_sequence."""
        _init_test_context()
        agent = _ParallelAgent(llm_client=make_mock_llm_client(), num_parallel=5)
        await agent.execute(_HI)
        buf = call_log_buffer.get([])
        # 1 sequential + 5 parallel = 6 entries
        assert len(buf) == 6, "Expected 6 entries, got {0}".format(len(buf))
        sequences = [entry[_CALL_SEQUENCE] for entry in buf]
        assert len(set(sequences)) == 6, "Expected 6 unique sequences, got {0}".format(sequences)

    @allure.story("Parent/sequence capture")
    @allure.title("call_sequence restarts at zero for each new turn after reset_buffer is called")
    async def test_consecutive_turns_each_start_at_zero(self):
        """Regression: sequence must restart at 0 for each new turn (reset_buffer)."""
        _init_test_context()
        parent = _nested_agents()
        await parent.execute(_HI)
        buf1 = call_log_buffer.get([])
        assert buf1[0][_CALL_SEQUENCE] == 0

        _init_test_context()
        await parent.execute(_HI)
        buf2 = call_log_buffer.get([])
        assert buf2[0][_CALL_SEQUENCE] == 0, "Turn 2 must restart at 0"
        assert buf2[1][_CALL_SEQUENCE] == 1


@allure.feature("BasePerformer JSON send")
@pytest.mark.asyncio
@pytest.mark.usefixtures("_strict_unavailable")
class TestSendJson:
    @allure.story("Successful parse")
    @allure.title("BasePerformer._send_json parses a clean JSON response from the LLM into the response model")
    async def test_returns_model_on_success(self):
        performer = _json_performer()
        with patch.object(performer, _SEND_METHOD, new=AsyncMock(return_value='{"key": "value"}')):
            output = await performer._send_json(_PROMPT, response_model=_KeyPayload)
        assert output == _KeyPayload(key="value")

    @allure.story("Decode failure")
    @allure.title(
        "BasePerformer._send_json raises immediately on the fallback path when the LLM returns "
        "non-JSON; bracket extraction has been removed",
    )
    async def test_decode_failure_raises_immediately_on_fallback(self):
        performer = _json_performer()
        with patch.object(
            performer,
            _SEND_METHOD,
            new=AsyncMock(return_value="not json at all"),
        ) as mock_send:
            with pytest.raises(ValueError, match="non-JSON response on fallback path"):
                await performer._send_json(_PROMPT, retries=2, response_model=_KeyPayload)
        assert mock_send.call_count == 1

    @allure.story("Decode failure")
    @allure.title(
        "BasePerformer._send_json no longer recovers JSON embedded in prose via bracket extraction; "
        "the call raises instead",
    )
    async def test_decode_failure_does_not_extract_from_prose(self):
        performer = _json_performer()
        body = 'noise {"extracted": true} noise'
        with patch.object(performer, _SEND_METHOD, new=AsyncMock(return_value=body)):
            with pytest.raises(ValueError, match="non-JSON response on fallback path"):
                await performer._send_json(_PROMPT, retries=0, response_model=_KeyPayload)

    @allure.story("Error handling")
    @allure.title(
        "Non-JSON exceptions raised by _send propagate out of _send_json instead of being swallowed as parse errors",
    )
    async def test_non_json_exception_propagates(self):
        performer = _json_performer()
        with patch.object(performer, _SEND_METHOD, new=_bad_send):
            with pytest.raises(UnicodeDecodeError):
                await performer._send_json(_PROMPT, retries=0, response_model=_KeyPayload)

    @allure.story("Markdown fence recovery")
    @allure.title(
        "BasePerformer._send_json parses JSON wrapped in markdown fences on the fallback path",
    )
    async def test_fenced_json_parses_correctly(self):
        performer = _json_performer()
        fenced = '```json\n{"key": "val"}\n```'
        with patch.object(performer, _SEND_METHOD, new=AsyncMock(return_value=fenced)):
            output = await performer._send_json(_PROMPT, response_model=_KeyPayload)
        assert output == _KeyPayload(key="val")

    @allure.story("Decode failure")
    @allure.title(
        "BasePerformer._send_json raises LLMJSONError with the original fenced response "
        "in raw_response when the fence-stripped content is still not valid JSON",
    )
    async def test_fenced_invalid_json_preserves_raw_in_error(self):
        performer = _json_performer()
        fenced = "```json\nnot valid json\n```"
        with patch.object(performer, _SEND_METHOD, new=AsyncMock(return_value=fenced)):
            with pytest.raises(ValueError) as exc_info:
                await performer._send_json(_PROMPT, response_model=_KeyPayload)
        assert exc_info.value.raw_response.startswith("```")
