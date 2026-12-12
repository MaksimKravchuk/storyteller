"""Builders shared by the ``tests/test_benchmarks_*.py`` modules."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

from benchmarks.harness import baselines
from benchmarks.harness.types import CapturedTurn, ElementPassRate, PinnedBaseline, ScenarioAggregate, ScenarioReport
from cast.schemas.turn_outputs import TurnOutputs
from config import Config


def _rate(element_id: str, *, passes: int, iterations: int, k_yes: int = 0, n_votes: int = 0) -> dict:
    return {
        "element_id": element_id,
        "label": element_id,
        "base_value": 2,
        "passes": passes,
        "iterations": iterations,
        "k_yes": k_yes,
        "n_votes": n_votes,
    }


def _aggregate_dict(*, scenario_id: str, mean: float, iterations: int, total: int, rates: list[dict]) -> dict:
    centre = int(round(mean))
    return {
        "scenario_id": scenario_id,
        "scenario_label": scenario_id,
        "iterations": iterations,
        "total_base": total,
        "mean_awarded": mean,
        "min_awarded": centre,
        "max_awarded": centre,
        "stdev_awarded": 1.0,
        "iteration_totals": [centre for _ in range(iterations)],
        "element_pass_rates": rates,
    }


def _pin_baseline(scenario_id: str, *, mean: float, noise: float, rates: list[ElementPassRate]) -> None:
    centre = int(round(mean))
    aggregate = ScenarioAggregate(
        scenario_id=scenario_id,
        scenario_label=scenario_id,
        iterations=3,
        total_base=10,
        mean_awarded=mean,
        min_awarded=centre,
        max_awarded=centre,
        element_pass_rates=rates,
        iteration_totals=[centre, centre, centre],
        stdev_awarded=noise,
    )
    baselines.write_baseline(
        PinnedBaseline(
            aggregate=aggregate,
            baselined_at="2026-06-20T00:00:00+00:00",
            engine_git_sha="cafef00d",
            engine_models={},
            iterations=3,
            noise_floor_stdev=noise,
        ),
    )


def _predicate_for(elements: list, element_id: str) -> Callable:
    """Look up the deterministic check callable by element id."""
    for element in elements:
        if element.id == element_id:
            assert callable(element.check), "{0} is not a deterministic element".format(element_id)
            return element.check
    raise KeyError(element_id)


def _turn(index: int, player_action: str, outputs: TurnOutputs, narration: str = "") -> CapturedTurn:
    """Build a :class:`CapturedTurn` fixture — narration defaults to empty."""
    return CapturedTurn(
        index=index,
        player_action=player_action,
        narration=narration,
        turn_outputs=outputs,
        duration_ms=0,
    )


def _cfg() -> Config:
    return Config(openai_api_key="sk-test", anthropic_api_key=None)


def _write_json(path: Path, payload: Any) -> Path:
    """Persist ``payload`` as a JSON archive file and return its path."""
    path.write_text(json.dumps(payload), encoding="utf-8")
    return path


def _aggregate_payload(
    *,
    scenario_id: str = "memory",
    mean: float = 7.0,
    low_high: tuple[int, int] = (6, 8),
    stdev: float = 0.5,
    element_pass_rates: list[dict] | None = None,
) -> dict:
    """Build a synthetic three-iteration aggregate archive payload."""
    iterations = 3
    low, high = low_high
    default_rate = dict(element_id="e1", label="recall", base_value=3, passes=2, iterations=iterations)
    return dict(
        scenario_id=scenario_id,
        scenario_label=scenario_id,
        iterations=iterations,
        total_base=10,
        mean_awarded=mean,
        min_awarded=low,
        max_awarded=high,
        stdev_awarded=stdev,
        iteration_totals=[low, high, high],
        element_pass_rates=element_pass_rates or [default_rate],
    )


def _scenario_report(scenario_id: str = "s1", **overrides: Any) -> ScenarioReport:
    """Build a minimal :class:`ScenarioReport`; any field can be overridden."""
    fields: dict[str, Any] = {
        "scenario_label": scenario_id,
        "iteration": 0,
        "total_base": 5,
        "total_awarded": 3,
        "element_scores": [],
        "captured_turns": [],
        "panel": [],
        "skipped_panel_candidates": [],
        "engine_git_sha": "abcdef1",
        "engine_models": {},
        "started_at": "2026-04-20T00:00:00+00:00",
        "duration_seconds": 1.0,
    }
    fields.update(overrides)
    return ScenarioReport(scenario_id=scenario_id, **fields)
