"""Scenario execution internals: engine prep, turn driving, scoring.

Also owns the benchmark-mode engine temperature overrides read from environment variables, and the
per-scenario reliability-counter reset + snapshot. The engine itself resets counters at every turn boundary inside
``engine.session_ops``; scenarios drive the engine directly, so the counters are reset once at the start of each
scenario and snapshotted once at the end into ``{agent: {event_type: count}}``.

Two env-var shapes override temperature: ``BENCHMARK_TEMPERATURE_OVERRIDE`` (every engine role) and
``BENCHMARK_<ROLE>_TEMPERATURE`` (per role, wins over the global value). With neither set the engine uses the
temperature each ``ModelConfig`` carries, preserving production behaviour.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from benchmarks.harness import scoring, snapshots as snapshots_module
from benchmarks.harness.transcript import NarratorCapture
from benchmarks.harness.types import CapturedTurn
from cast import _reliability_metrics as reliability_metrics
from engine.factory import create_engine

if TYPE_CHECKING:
    from benchmarks.harness.types import ElementScore, PanelMember, Scenario, ScenarioState


_ROLES = ("director", "agent", "narrator", "dramaturge")
_GLOBAL_VAR = "BENCHMARK_TEMPERATURE_OVERRIDE"
_ROLE_VAR_TEMPLATE = "BENCHMARK_{role}_TEMPERATURE"


def _parse_float(raw: str | None) -> float | None:
    """Return a float from ``raw``, or ``None`` if absent or unparseable."""
    if raw is None:
        return None
    try:
        return float(raw)
    except ValueError:
        return None


def _resolve_role_temp(role: str, global_temp: float | None) -> float | None:
    """Pick the temperature for ``role``: per-role var wins, else the global value."""
    per_role_var = _ROLE_VAR_TEMPLATE.format(role=role.upper())
    per_role = _parse_float(os.environ.get(per_role_var))
    return global_temp if per_role is None else per_role


def load_temperature_overrides() -> dict[str, float] | None:
    """Return a ``{role: temperature}`` dict when any override env var is set.

    Returns ``None`` when neither global nor per-role variables are present,
    so callers can cheaply check ``if overrides is None`` before branching.
    """
    global_temp = _parse_float(os.environ.get(_GLOBAL_VAR))

    role_temps: dict[str, float] = {}
    for role in _ROLES:
        candidate = _resolve_role_temp(role, global_temp)
        if candidate is not None:
            role_temps[role] = candidate

    return role_temps if role_temps else None


def reset_for_scenario() -> None:
    """Initialise an empty counter map ahead of a scenario's first turn."""
    reliability_metrics.reset_counters()


def collect_reliability_counts() -> dict[str, dict[str, int]]:
    """Snapshot the counters into the JSON-safe nested-dict shape."""
    raw = reliability_metrics.snapshot_counters()
    out: dict[str, dict[str, int]] = {}
    for (agent, event_type), count in raw.items():
        out.setdefault(agent, {})[event_type] = count
    return out


@dataclass(frozen=True)
class _ExecutionResult:
    """Internal container for one scenario execution's scored output."""

    element_scores: list[ElementScore]
    captured_turns: list[CapturedTurn]
    started_at: str
    duration_seconds: float
    reliability_counts: dict[str, dict[str, int]]


async def _prepare_engine(
    cfg: Any,
    scenario_state: ScenarioState,
) -> tuple[Any, NarratorCapture]:
    """Restore the engine from the seeded state and install the capture hook.

    Reads ``BENCHMARK_TEMPERATURE_OVERRIDE`` / ``BENCHMARK_<ROLE>_TEMPERATURE``
    env vars and pins engine LLM temperatures when set. Production callers never
    set these vars, so the override is harness-scoped.
    """
    # Benchmarks score narration on curated, deterministic scenarios. The
    # content-safety moderator would reject some scripted player actions (e.g.
    # combat premises) and is irrelevant to narration scoring, so it is disabled
    # for the harness — measure narration, not moderation.
    cfg = cfg.model_copy(update={"safety_enabled": False})
    engine = create_engine(
        cfg,
        temperature_override=load_temperature_overrides(),
    )
    await engine.restore_session(
        scenario_state.game_state,
        scenario_state.game_state.knowledge_graph,
        scenario_state.events,
    )
    capture = NarratorCapture()
    capture.attach(engine)
    return engine, capture


async def _capture_single_turn(
    engine: Any,
    capture: NarratorCapture,
    turn_index: int,
    script_turn: Any,
) -> CapturedTurn:
    """Drive one scripted action through the engine and package the output."""
    turn_start = time.monotonic()
    action = script_turn.player_action
    narration = await engine.process_action(action)
    turn_outputs = capture.pop_next()
    duration_ms = int((time.monotonic() - turn_start) * 1000)
    return CapturedTurn(
        index=turn_index,
        player_action=action,
        narration=narration,
        turn_outputs=turn_outputs,
        duration_ms=duration_ms,
    )


async def _drive_turns(
    engine: Any,
    capture: NarratorCapture,
    scenario: Scenario,
    scenario_state: ScenarioState,
) -> tuple[list[CapturedTurn], list[Any]]:
    """Walk the script turn-by-turn, capturing narration + snapshots."""
    snapshots: list[Any] = [snapshots_module.snapshot(scenario_state.game_state)]
    captured_turns: list[CapturedTurn] = []
    # while+pop avoids await inside a for-header (WPS476).
    pending: list[tuple[int, Any]] = list(enumerate(scenario.script))
    while pending:
        turn_index, script_turn = pending.pop(0)
        captured_turns.append(await _capture_single_turn(engine, capture, turn_index, script_turn))
        snapshots.append(snapshots_module.snapshot(scenario_state.game_state))
    return captured_turns, snapshots


async def _score_bundle(
    scenario: Scenario,
    cfg: Any,
    panel_members: list[PanelMember],
    turns: list[CapturedTurn],
    snapshots: list[Any],
) -> list[ElementScore]:
    """Run :func:`score_scenario` and return only the element scores."""
    return await scoring.score_scenario(
        scenario.elements,
        turns,
        snapshots,
        panel=panel_members,
        cfg=cfg,
    )


async def _run_script(
    scenario: Scenario,
    cfg: Any,
) -> tuple[list[CapturedTurn], list[Any]]:
    """Build the engine, restore state, drive every scripted turn.

    Resets the reliability counters before the script runs so the
    snapshot captured by :func:`execute_scenario` reflects only this
    scenario's silent fallbacks and validation retries.
    """
    reset_for_scenario()
    scenario_state = scenario.build_state()
    engine, capture = await _prepare_engine(cfg, scenario_state)
    return await _drive_turns(engine, capture, scenario, scenario_state)


async def execute_scenario(
    scenario: Scenario,
    cfg: Any,
    panel_members: list[PanelMember],
) -> _ExecutionResult:
    """Build the engine, drive the script, score the elements."""
    started_at = datetime.now(timezone.utc).isoformat()
    run_start = time.monotonic()
    turns, snapshots = await _run_script(scenario, cfg)
    scores = await _score_bundle(scenario, cfg, panel_members, turns, snapshots)
    return _ExecutionResult(
        element_scores=scores,
        captured_turns=turns,
        started_at=started_at,
        duration_seconds=time.monotonic() - run_start,
        reliability_counts=collect_reliability_counts(),
    )
