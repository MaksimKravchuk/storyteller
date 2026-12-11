"""Read / write pinned :class:`PinnedBaseline` JSON under ``benchmarks/baselines/``.

Baselines are git-tracked so the canonical "current main" reference travels with
the repo. Each scenario has at most one baseline file at
``benchmarks/baselines/<scenario_id>.json``. Also holds the dict<->dataclass codec for
:class:`ScenarioAggregate`, shared with the CLI readers of ``*_aggregate.json`` archives.
"""

from __future__ import annotations

import json
from pathlib import Path

from benchmarks.harness.archive import sanitise_filename
from benchmarks.harness.types import ElementPassRate, PinnedBaseline, ScenarioAggregate


_BASELINES_DIR_NAME = "baselines"
_ENCODING = "utf-8"
_KEY_ITERATIONS = "iterations"
_KEY_AGGREGATE = "aggregate"


def baselines_dir() -> Path:
    """Return the baselines directory, creating it on first access."""
    package_root = Path(__file__).resolve().parent.parent
    archive_path = package_root / _BASELINES_DIR_NAME
    archive_path.mkdir(parents=True, exist_ok=True)
    return archive_path


def baseline_path(scenario_id: str) -> Path:
    """Return the canonical file path for a scenario's pinned baseline."""
    return baselines_dir() / "{0}.json".format(sanitise_filename(scenario_id))


def write_baseline(baseline: PinnedBaseline) -> Path:
    """Serialise ``baseline`` to ``benchmarks/baselines/<scenario>.json``."""
    path = baseline_path(baseline.aggregate.scenario_id)
    payload = {
        "baselined_at": baseline.baselined_at,
        "engine_git_sha": baseline.engine_git_sha,
        "engine_models": dict(baseline.engine_models),
        _KEY_ITERATIONS: baseline.iterations,
        "noise_floor_stdev": baseline.noise_floor_stdev,
        _KEY_AGGREGATE: aggregate_to_dict(baseline.aggregate),
    }
    path.write_text(
        json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False),
        encoding=_ENCODING,
    )
    return path


def read_baseline(scenario_id: str) -> PinnedBaseline | None:
    """Read a pinned baseline; return ``None`` when none has been pinned."""
    path = baseline_path(scenario_id)
    if not path.is_file():
        return None
    payload = json.loads(path.read_text(encoding=_ENCODING))
    return PinnedBaseline(
        aggregate=aggregate_from_dict(payload[_KEY_AGGREGATE]),
        baselined_at=payload["baselined_at"],
        engine_git_sha=payload["engine_git_sha"],
        engine_models=dict(payload.get("engine_models", {})),
        iterations=payload[_KEY_ITERATIONS],
        noise_floor_stdev=payload["noise_floor_stdev"],
    )


def list_baselines() -> list[str]:
    """Return scenario ids that have a pinned baseline, sorted alphabetically."""
    return sorted(path.stem for path in baselines_dir().glob("*.json"))


def _rate_to_dict(rate: ElementPassRate) -> dict:
    """Flat dict shape for one :class:`ElementPassRate` row."""
    return {
        "element_id": rate.element_id,
        "label": rate.label,
        "base_value": rate.base_value,
        "passes": rate.passes,
        _KEY_ITERATIONS: rate.iterations,
        "k_yes": rate.k_yes,
        "n_votes": rate.n_votes,
    }


def _rate_from_dict(rate: dict) -> ElementPassRate:
    """Rebuild an :class:`ElementPassRate` from its serialised dict shape.

    ``k_yes`` / ``n_votes`` default to 0 so baselines pinned before judge tallies
    were retained still load (the Bayesian layer falls back to pass-counts).
    """
    return ElementPassRate(
        element_id=rate["element_id"],
        label=rate["label"],
        base_value=rate["base_value"],
        passes=rate["passes"],
        iterations=rate[_KEY_ITERATIONS],
        k_yes=rate.get("k_yes", 0),
        n_votes=rate.get("n_votes", 0),
    )


def aggregate_to_dict(aggregate: ScenarioAggregate) -> dict:
    """Serialise a :class:`ScenarioAggregate` without losing nested rates."""
    return {
        "scenario_id": aggregate.scenario_id,
        "scenario_label": aggregate.scenario_label,
        _KEY_ITERATIONS: aggregate.iterations,
        "total_base": aggregate.total_base,
        "mean_awarded": aggregate.mean_awarded,
        "min_awarded": aggregate.min_awarded,
        "max_awarded": aggregate.max_awarded,
        "stdev_awarded": aggregate.stdev_awarded,
        "iteration_totals": list(aggregate.iteration_totals),
        "element_pass_rates": [_rate_to_dict(rate) for rate in aggregate.element_pass_rates],
    }


def aggregate_from_dict(payload: dict) -> ScenarioAggregate:
    """Rebuild a :class:`ScenarioAggregate` from a baseline JSON payload."""
    return ScenarioAggregate(
        scenario_id=payload["scenario_id"],
        scenario_label=payload["scenario_label"],
        iterations=payload[_KEY_ITERATIONS],
        total_base=payload["total_base"],
        mean_awarded=payload["mean_awarded"],
        min_awarded=payload["min_awarded"],
        max_awarded=payload["max_awarded"],
        element_pass_rates=[_rate_from_dict(rate) for rate in payload.get("element_pass_rates", [])],
        iteration_totals=list(payload.get("iteration_totals", [])),
        stdev_awarded=payload.get("stdev_awarded", float(0)),
    )
