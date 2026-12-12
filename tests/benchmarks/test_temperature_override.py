"""Tests for ``load_temperature_overrides`` env parsing and its consumer seam.

The seam cases are the load-bearing assertions for issue #278 — that the env
var loaded by ``load_temperature_overrides`` reaches the engine factory's
``temperature_override`` kwarg through ``_prepare_engine``.
"""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Mapping
from unittest.mock import AsyncMock, MagicMock, patch

import allure
import pytest

from benchmarks.harness import _run_execution

pytestmark = [
    allure.epic("Benchmarks"),
    allure.feature("Engine temperature pinning"),
]


@dataclass(frozen=True)
class _Env:
    """Env-var names involved in the override contract."""

    global_var: str = "BENCHMARK_TEMPERATURE_OVERRIDE"
    narrator_var: str = "BENCHMARK_NARRATOR_TEMPERATURE"
    per_role: str = "BENCHMARK_{0}_TEMPERATURE"
    roles: tuple[str, ...] = ("DIRECTOR", "AGENT", "NARRATOR", "DRAMATURGE")


@dataclass(frozen=True)
class _Temps:
    """Temperature values used across the test suite."""

    pinned: float = float(0)  # benchmark-pinned T=0 for run-to-run determinism
    partial: float = 0.25
    other: float = 0.4


ENV = _Env()
TEMPS = _Temps()
ALL_ROLES_PINNED: Mapping[str, float] = MappingProxyType(
    {
        "director": TEMPS.pinned,
        "agent": TEMPS.pinned,
        "narrator": TEMPS.pinned,
        "dramaturge": TEMPS.pinned,
    },
)

_LOAD_CASES = (
    pytest.param({}, None, id="returns None when no override env var is present"),
    pytest.param(
        {ENV.global_var: str(TEMPS.pinned)},
        dict(ALL_ROLES_PINNED),
        id="global var applies to every role",
    ),
    pytest.param(
        {ENV.narrator_var: str(TEMPS.partial)},
        {"narrator": TEMPS.partial},
        id="per-role var pins only that role",
    ),
    pytest.param(
        {ENV.global_var: str(TEMPS.pinned), ENV.narrator_var: str(TEMPS.other)},
        {**ALL_ROLES_PINNED, "narrator": TEMPS.other},
        id="per-role var overrides the global value for that role",
    ),
    pytest.param({ENV.global_var: "not-a-float"}, None, id="unparseable values are ignored"),
)

_SEAM_CASES = (
    pytest.param(
        {ENV.global_var: str(TEMPS.pinned)},
        dict(ALL_ROLES_PINNED),
        id="env override flows into create_engine's temperature_override kwarg",
    ),
    pytest.param({}, None, id="absent env vars pass temperature_override=None to the factory"),
)


def _set_env(monkeypatch: pytest.MonkeyPatch, env: Mapping[str, str]) -> None:
    """Drop every override var, then set exactly ``env``."""
    monkeypatch.delenv(ENV.global_var, raising=False)
    for role in ENV.roles:
        monkeypatch.delenv(ENV.per_role.format(role), raising=False)
    for env_name, env_value in env.items():
        monkeypatch.setenv(env_name, env_value)


async def _invoke_prepare_engine_with_factory_mock() -> Mapping[str, object]:
    """Drive ``_prepare_engine`` through a mocked factory and return the kwargs it saw."""
    fake_engine = MagicMock(name="engine")
    fake_engine.restore_session = AsyncMock()
    scenario_state = MagicMock(name="scenario_state")
    scenario_state.game_state = MagicMock(name="game_state")
    scenario_state.events = []

    factory_mock = MagicMock(return_value=fake_engine)
    with (
        patch("benchmarks.harness._run_execution.create_engine", factory_mock),
        patch(
            "benchmarks.harness._run_execution.NarratorCapture",
            autospec=True,
        ),
    ):
        await _run_execution._prepare_engine(MagicMock(name="cfg"), scenario_state)
        _, captured_kwargs = factory_mock.call_args
    return captured_kwargs


@allure.story("load_temperature_overrides")
@allure.title("load_temperature_overrides: {env} -> {expected}")
@pytest.mark.parametrize(("env", "expected"), _LOAD_CASES)
def test_load_temperature_overrides(
    monkeypatch: pytest.MonkeyPatch,
    env: Mapping[str, str],
    expected: Mapping[str, float] | None,
) -> None:
    """Global var pins every role, per-role vars win, garbage and absence yield None."""
    _set_env(monkeypatch, env)
    assert _run_execution.load_temperature_overrides() == expected


@allure.story("Consumer seam — benchmark _prepare_engine")
@allure.title("_prepare_engine forwards temperature_override for env {env}")
@pytest.mark.asyncio
@pytest.mark.parametrize(("env", "expected"), _SEAM_CASES)
async def test_prepare_engine_forwards_override(
    monkeypatch: pytest.MonkeyPatch,
    env: Mapping[str, str],
    expected: Mapping[str, float] | None,
) -> None:
    """The env value must flow all the way to ``create_engine``; unset means ``None``."""
    _set_env(monkeypatch, env)
    captured_kwargs = await _invoke_prepare_engine_with_factory_mock()
    assert captured_kwargs["temperature_override"] == expected
