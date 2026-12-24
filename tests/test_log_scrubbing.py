"""Tests for the log-scrubbing patcher used across production and tests."""

from __future__ import annotations

import io
import logging
from collections.abc import Callable
from typing import TYPE_CHECKING

import allure
import pytest
from loguru import logger

import run_server
from log_scrubbing import (
    LOGURU_DIAGNOSE_ENABLED,
    REDACTED,
    install_scrubber,
    scrub_log_record,
    scrub_secrets,
)

if TYPE_CHECKING:
    from loguru import Record

pytestmark = [allure.epic("Engine & LLM Infrastructure"), allure.feature("Log scrubbing")]


def _raise_with_secret_local(api_key: str) -> None:
    """Raise with ``api_key`` bound as a frame local.

    loguru's ``diagnose=True`` renders every frame's local values into the
    formatted traceback, so this is exactly the shape that leaked
    ``Config(openai_api_key=...)`` into production logs.
    """
    raise ValueError("boom")


class _ConfigureSpy:
    """Record the kwargs of every ``loguru.logger.configure`` call."""

    def __init__(self) -> None:
        self.calls: list[dict] = []

    def __call__(self, **kwargs: object) -> None:
        self.calls.append(dict(kwargs))


class TestScrubSecretsPatterns:
    @allure.story("OpenAI key patterns")
    @allure.title("scrub_secrets replaces an ``sk-`` OpenAI-style API key inline")
    def test_openai_key_pattern(self) -> None:
        text = "Authorization failed with key=sk-abcdefghijklmnopqrstuv trailing"
        result = scrub_secrets(text)
        assert "sk-abcdefghijklmnopqrstuv" not in result
        assert "sk-***REDACTED***" in result
        assert "trailing" in result

    @allure.story("OpenAI key patterns")
    @allure.title("scrub_secrets replaces an ``sk-proj-`` OpenAI project key inline")
    def test_openai_project_key_pattern(self) -> None:
        text = "token sk-proj-ABCDEFGHIJKLMNOPQRSTUVWX here"
        result = scrub_secrets(text)
        assert "sk-proj-ABCDEFGHIJKLMNOPQRSTUVWX" not in result
        assert "sk-proj-***REDACTED***" in result

    @allure.story("Anthropic key patterns")
    @allure.title("scrub_secrets replaces an ``sk-ant-`` Anthropic key and keeps the provider hint")
    def test_anthropic_key_pattern(self) -> None:
        text = "leaked sk-ant-api01ABCDEFGHIJKLMNOPQ oops"
        result = scrub_secrets(text)
        assert "sk-ant-api01ABCDEFGHIJKLMNOPQ" not in result
        assert "sk-ant-***REDACTED***" in result
        assert "sk-***REDACTED***" not in result

    @allure.story("Anthropic key patterns")
    @allure.title("scrub_secrets short key that does not meet length threshold is left alone")
    def test_short_key_not_matched(self) -> None:
        text = "not-a-key sk-short rest"
        assert scrub_secrets(text) == text

    @allure.story("Authorization header")
    @allure.title("scrub_secrets redacts a full ``Authorization: Bearer ...`` header line")
    def test_authorization_header(self) -> None:
        text = "GET /v1 Authorization: Bearer abc1234567890xyz9876 end"
        result = scrub_secrets(text)
        assert "abc1234567890xyz9876" not in result
        assert "Authorization: Bearer ***REDACTED***" in result

    @allure.story("Authorization header")
    @allure.title("scrub_secrets redacts a naked ``Bearer <token>`` reference")
    def test_bearer_inline(self) -> None:
        text = "sent bearer abc1234567890xyz9876foo now"
        result = scrub_secrets(text)
        assert "abc1234567890xyz9876foo" not in result
        assert "Bearer ***REDACTED***" in result

    @allure.story("Database URL")
    @allure.title("scrub_secrets strips the userinfo from a postgres DSN leaving host and path")
    def test_postgres_dsn(self) -> None:
        text = "connect postgres://admin:supersecret@db.internal:5432/app now"
        result = scrub_secrets(text)
        assert "supersecret" not in result
        assert "postgres://***REDACTED***@db.internal:5432/app" in result

    @allure.story("No-op path")
    @allure.title("scrub_secrets returns the input unchanged when no secrets are present")
    def test_noop(self) -> None:
        text = "agent=Director duration_ms=42 prompt_tokens=100"
        assert scrub_secrets(text) == text

    @allure.story("No-op path")
    @allure.title("scrub_secrets returns an empty string unchanged without raising")
    def test_empty_input(self) -> None:
        assert scrub_secrets("") == ""


@allure.story("Environment replacement")
class TestScrubSecretsEnvValues:
    @allure.title("scrub_secrets replaces literal OPENAI_API_KEY value from the current environment")
    def test_env_var_literal_replaced(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("OPENAI_API_KEY", "my-very-own-secret-value-12345")
        text = "calling api with key my-very-own-secret-value-12345 and more"
        result = scrub_secrets(text)
        assert "my-very-own-secret-value-12345" not in result
        assert REDACTED in result

    @allure.title("scrub_secrets ignores env values shorter than the minimum secret length threshold")
    def test_short_env_value_ignored(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setenv("GITHUB_TOKEN", "short")
        text = "some short literal in output"
        assert scrub_secrets(text) == text

    @allure.title("scrub_secrets accepts caller-supplied extra_values and redacts them alongside env values")
    def test_extra_values_redacted(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.delenv("OPENAI_API_KEY", raising=False)
        text = "leaking custom-secret-value-1234 in the middle"
        result = scrub_secrets(text, extra_values=("custom-secret-value-1234",))
        assert "custom-secret-value-1234" not in result
        assert REDACTED in result


def _emitted_record(message: str, **extra: object) -> Record:
    """Log through the global logger, whose patcher conftest installed, and return what a sink receives."""
    records: list[Record] = []
    handler_id = logger.add(lambda emitted: records.append(emitted.record), level="DEBUG")
    try:
        logger.bind(**extra).info(message)
    finally:
        logger.remove(handler_id)
    return records[0]


@allure.story("Loguru patcher")
class TestScrubLogRecord:
    @allure.title("A sink receives the message with its secret redacted")
    def test_mutates_message(self) -> None:
        record = _emitted_record("key sk-abcdefghijklmnopqrstuv tail")
        assert record["message"] == "key sk-***REDACTED*** tail"

    @allure.title("A sink receives string extras with their secrets redacted")
    def test_mutates_string_extras(self) -> None:
        record = _emitted_record("clean message", payload="sk-ant-api01ABCDEFGHIJKLMNOPQ")
        assert record["extra"]["payload"] == "sk-ant-***REDACTED***"

    @allure.title("scrub_log_record leaves non-string extras untouched")
    def test_leaves_numeric_extras_alone(self) -> None:
        record = _emitted_record("clean", duration_ms=42, count=7)
        assert record["extra"]["duration_ms"] == 42
        assert record["extra"]["count"] == 7


@allure.story("Stdlib logging")
@pytest.mark.parametrize("log", [logging.getLogger("uvicorn").warning, logging.warning], ids=["logger", "module"])
@allure.title("A stdlib record reaches loguru sinks scrubbed and attributed to the code that logged it")
def test_stdlib_records_are_scrubbed_and_attributed(log: Callable[[str], None]) -> None:
    root = logging.getLogger()
    handlers: list[logging.Handler] = [run_server._InterceptHandler()]
    records: list[Record] = []
    handler_id = logger.add(lambda emitted: records.append(emitted.record), level="DEBUG")
    others, root.handlers = root.handlers, handlers
    try:
        log("key sk-abcdefghijklmnopqrstuv")
    finally:
        root.handlers = others
        logger.remove(handler_id)
    assert [(record["message"], record["name"], record["level"].name) for record in records] == [
        ("key sk-***REDACTED***", __name__, "WARNING")
    ]


class TestInstallScrubber:
    @allure.story("Install idempotence")
    @allure.title("install_scrubber configures the patcher and is safe to call multiple times")
    def test_install_is_idempotent(self, monkeypatch: pytest.MonkeyPatch) -> None:
        spy = _ConfigureSpy()
        monkeypatch.setattr(logger, "configure", spy)
        install_scrubber()
        install_scrubber()
        assert len(spy.calls) == 2
        for call_kwargs in spy.calls:
            assert call_kwargs == {"patcher": scrub_log_record}


@allure.story("Traceback secret safety")
class TestTracebackDiagnoseSecretSafety:
    """The message patcher cannot reach loguru's diagnose traceback rendering;
    production sinks must disable ``diagnose`` instead."""

    @allure.title("The production diagnose setting logs the exception but never renders the secret frame-local")
    def test_diagnose_disabled_sink_does_not_leak_secret(self) -> None:
        secret = "sk-proj-{}".format("A" * 40)
        captured = self._capture_exception_log(secret, diagnose=LOGURU_DIAGNOSE_ENABLED)
        assert "boom" in captured
        assert secret not in captured

    @allure.title("Control: with diagnose enabled the same secret WOULD leak, proving the guard is load-bearing")
    def test_diagnose_enabled_sink_would_leak_secret(self) -> None:
        secret = "sk-proj-{}".format("B" * 40)
        captured = self._capture_exception_log(secret, diagnose=True)
        assert secret in captured

    def _capture_exception_log(self, secret: str, *, diagnose: bool) -> str:
        sink = io.StringIO()
        handler_id = logger.add(sink, level="DEBUG", colorize=False, backtrace=False, diagnose=diagnose)
        try:
            _raise_with_secret_local(secret)
        except ValueError:
            logger.opt(exception=True).error("request failed")
        finally:
            logger.remove(handler_id)
        return sink.getvalue()
