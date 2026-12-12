"""Builders shared by the ``tests/test_benchmarks_*.py`` modules."""

from __future__ import annotations

from typing import Callable

from benchmarks.harness import baselines
from benchmarks.harness.types import CapturedTurn, ElementPassRate, PinnedBaseline, ScenarioAggregate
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
