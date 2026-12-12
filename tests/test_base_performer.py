"""Tests for BasePerformer.execute — agent-stack tracking and exception safety."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import allure
import pytest
from pydantic import BaseModel

from cast import _performer_retry as _performer_retry_mod, base_performer_class as base_performer_class_mod
from llm import call_logger as call_logger_mod, message as message_mod
from prompts.base_template import PromptTemplate
from tests import (
    base_performer_helpers as base_performer_helpers_mod,
    base_performer_nested as base_performer_nested_mod,
)

_strip_markdown_fence = _performer_retry_mod._strip_markdown_fence
BasePerformer = base_performer_class_mod.BasePerformer
reset_buffer = call_logger_mod.reset_buffer
LLMResponse = message_mod.LLMResponse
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

_INPUT = "input"
_captured_stack: list[str] = []


@pytest.fixture(autouse=True)
def _clean_stack():
    _captured_stack.clear()
    reset_buffer()
    yield
    reset_buffer()


@allure.epic("Engine & LLM Infrastructure")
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


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("BasePerformer execution")
class TestBasePerformerExecuteNested:
    @allure.story("Nested execution")
    @allure.title("When an outer performer delegates to an inner one, both names appear on the agent stack in order")
    @pytest.mark.asyncio
    async def test_nested_stack_is_correct(self):
        await OuterDelegator(target=_captured_stack).execute(_INPUT)
        assert "OuterDelegator" in _captured_stack
        assert "StackRecorder" in _captured_stack
        assert _captured_stack.index("OuterDelegator") < _captured_stack.index("StackRecorder")

    @allure.story("Exception safety")
    @allure.title("An outer execute()'s finally block restores the agent stack even if the inner execute() raises")
    @pytest.mark.asyncio
    async def test_nested_stack_restored_after_inner_raises(self):
        """Outer execute's finally must fire correctly even if inner execute raises."""
        before = list(get_stack())
        await OuterCatcher(llm_client=make_mock(), system_prompt_template=EMPTY_PROMPT).execute(_INPUT)
        assert list(get_stack()) == before

    @allure.story("Context propagation")
    @allure.title("BasePerformer.execute forwards the caller-supplied context dict into act()")
    @pytest.mark.asyncio
    async def test_context_passed_to_act(self):
        received = {}
        performer = ContextCapture(received=received)
        await performer.execute(_INPUT, context={"key": "value"})
        assert received == {"key": "value"}

    @allure.story("Context propagation")
    @allure.title("BasePerformer.execute defaults the context passed to act() to an empty dict when none is provided")
    @pytest.mark.asyncio
    async def test_empty_context_is_empty_dict(self):
        ctx_holder = {}
        await ContextRawCapture(holder=ctx_holder).execute("x")
        assert not ctx_holder["ctx"]


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("BasePerformer JSON send")
class TestStripMarkdownFence:
    @allure.story("Markdown fence stripping")
    @allure.title("_strip_markdown_fence returns bare JSON unchanged")
    def test_bare_json_unchanged(self):
        assert _strip_markdown_fence('{"key": "value"}') == '{"key": "value"}'

    @allure.story("Markdown fence stripping")
    @allure.title("_strip_markdown_fence strips ```json fences")
    def test_strips_json_fenced(self):
        result = _strip_markdown_fence('```json\n{"key": "value"}\n```')
        assert result == '{"key": "value"}'

    @allure.story("Markdown fence stripping")
    @allure.title("_strip_markdown_fence strips plain fences without language tag")
    def test_strips_plain_fence(self):
        result = _strip_markdown_fence('```\n{"key": "value"}\n```')
        assert result == '{"key": "value"}'

    @allure.story("Markdown fence stripping")
    @allure.title("_strip_markdown_fence strips leading and trailing whitespace")
    def test_strips_whitespace(self):
        result = _strip_markdown_fence('  {"key": "value"}  ')
        assert result == '{"key": "value"}'

    @allure.story("Markdown fence stripping")
    @allure.title("_strip_markdown_fence returns prose as-is when no fence is present")
    def test_prose_returned_as_is(self):
        assert _strip_markdown_fence("not json at all") == "not json at all"

    @allure.story("Markdown fence stripping")
    @allure.title("_strip_markdown_fence strips uppercase ```JSON fences without including the tag in the content")
    def test_strips_uppercase_json_tag(self):
        result = _strip_markdown_fence('```JSON\n{"key": "value"}\n```')
        assert result == '{"key": "value"}'

    @allure.story("Markdown fence stripping")
    @allure.title("_strip_markdown_fence strips fences even with trailing text after closing ```")
    def test_strips_fence_with_trailing_text(self):
        raw = '```json\n{"key": "value"}\n```\nNote: here you go.'
        result = _strip_markdown_fence(raw)
        assert result == '{"key": "value"}'


_MESSAGE_KEY = "message"


_EMPTY_PROMPT = PromptTemplate([])


class _OKLogging(BasePerformer):
    async def act(self, input_data, context):
        return "hello"


class _RaiserLogging(BasePerformer):
    async def act(self, input_data, context):
        raise ValueError("boom")


class _KeyPayload(BaseModel):
    key: str


class _JsonLogging(BasePerformer):
    async def act(self, input_data, context):
        return await self._send_json(input_data, response_model=_KeyPayload)


@pytest.fixture(autouse=True)
def _clean_logging():
    reset_buffer()
    yield
    reset_buffer()


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("BasePerformer logging")
class TestExecuteLogging:
    @allure.story("Start/done records")
    @allure.title(
        "BasePerformer.execute emits a 'start' log record and a 'done' record with duration_ms on the happy path"
    )
    @pytest.mark.asyncio
    async def test_emits_start_and_done_logs(self, loguru_sink):
        await _OKLogging(llm_client=MagicMock(), system_prompt_template=_EMPTY_PROMPT).execute("input")
        messages = [rec[_MESSAGE_KEY] for rec in loguru_sink]
        has_start = any("| start" in msg and "_OKLogging" in msg for msg in messages)
        done_messages = [msg for msg in messages if "| done" in msg and "_OKLogging" in msg]
        has_done = any("duration_ms=" in msg for msg in done_messages)
        assert has_start
        assert has_done

    @allure.story("Error records")
    @allure.title("BasePerformer.execute emits an ERROR log that captures the exception type, duration, and traceback")
    @pytest.mark.asyncio
    async def test_error_log_has_exc_type(self, loguru_sink):
        with pytest.raises(ValueError):
            await _RaiserLogging(llm_client=MagicMock(), system_prompt_template=_EMPTY_PROMPT).execute("input")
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
    @pytest.mark.asyncio
    async def test_send_json_decode_failure_raises_without_warnings(self, loguru_sink):
        performer = _JsonLogging(llm_client=MagicMock(), system_prompt_template=_EMPTY_PROMPT)
        strict_unavailable = AsyncMock(side_effect=NotImplementedError)
        with (
            patch("cast.base_performer_class._send_json_strict", new=strict_unavailable),
            patch.object(performer, "_send", new=AsyncMock(return_value="not json")),
        ):
            with pytest.raises(ValueError, match="non-JSON response on fallback path"):
                await performer._send_json("prompt", retries=1, response_model=_KeyPayload)
        warnings = [rec for rec in loguru_sink if rec["level"].name == "WARNING"]
        assert warnings == []


_HI = "hi"


def _mock_llm() -> AsyncMock:
    """Create a mock LLM client that returns a valid LLMResponse."""
    client = AsyncMock()
    client.model = "test-model"
    client.send_message = AsyncMock(
        return_value=LLMResponse(
            body="test response",
            model="test-model",
            usage={"prompt_tokens": 10, "completion_tokens": 5},
        )
    )
    return client


class _AgentB(BasePerformer):
    def __init__(self, llm_client):
        super().__init__(llm_client=llm_client, system_prompt_template=PromptTemplate())

    async def act(self, input_data: Any, context: dict) -> Any:
        await self._send("hello from B")
        return "done B"


class _AgentAWithChild(BasePerformer):
    """Agent that delegates to a child agent after sending its own message."""

    def __init__(self, llm_client, child):
        super().__init__(llm_client=llm_client, system_prompt_template=PromptTemplate())
        self.child = child

    async def act(self, input_data, context):
        await self._send("hello from A")
        await self.child.execute(input_data, context)
        return "done A"


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("Call chain logging")
class TestCallChainLogging:
    @allure.story("Structured LLM log")
    @allure.title(
        "BasePerformer._send emits a 'LLM |' structured log line tagged with agent, model, and prompt token count"
    )
    @pytest.mark.asyncio
    async def test_send_emits_llm_structured_log(self, loguru_sink):
        reset_buffer()
        agent = _AgentB(llm_client=_mock_llm())
        await agent.execute(_HI)
        llm_records = [rec for rec in loguru_sink if rec[_MESSAGE_KEY].startswith("LLM |")]
        assert len(llm_records) == 1
        msg = llm_records[0][_MESSAGE_KEY]
        assert "agent=_AgentB" in msg
        assert "model=test-model" in msg
        assert "prompt_tokens=10" in msg

    @allure.story("Structured LLM log")
    @allure.title("BasePerformer._send's LLM log line includes completion_tokens and a duration_ms measurement")
    @pytest.mark.asyncio
    async def test_send_log_has_completion_tokens(self, loguru_sink):
        reset_buffer()
        agent = _AgentB(llm_client=_mock_llm())
        await agent.execute(_HI)
        llm_records = [rec for rec in loguru_sink if rec[_MESSAGE_KEY].startswith("LLM |")]
        msg = llm_records[0][_MESSAGE_KEY]
        assert "completion_tokens=5" in msg
        assert "duration_ms=" in msg

    @allure.story("Parent agent in nested calls")
    @allure.title("A child agent's 'start' log record names the parent agent it was delegated from")
    @pytest.mark.asyncio
    async def test_execute_log_parent_in_nested_call(self, loguru_sink):
        reset_buffer()

        child = _AgentB(llm_client=_mock_llm())
        parent = _AgentAWithChild(llm_client=_mock_llm(), child=child)
        await parent.execute(_HI)
        start_records = [rec for rec in loguru_sink if "| start" in rec[_MESSAGE_KEY]]
        child_start = next(rec for rec in start_records if "_AgentB" in rec[_MESSAGE_KEY])
        assert "parent=_AgentAWithChild" in child_start[_MESSAGE_KEY]
