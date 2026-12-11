"""Implementation of the ``benchmarks compare`` subcommand.

Also owns the regression / improvement / noise classifiers (shared with the ``run`` auto-compare gate) and the
row + header formatting helpers for the per-element pass-rate table.
"""

from __future__ import annotations

import argparse
import json
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from benchmarks.cli._bayes_report import format_scenario_block
from benchmarks.harness.bayes._report import verdict_for_scenario


_REGRESSION: Literal["regression"] = "regression"
_IMPROVEMENT: Literal["improvement"] = "improvement"
_NOISE: Literal["noise"] = "noise"

Classification = Literal["regression", "improvement", "noise"]
PassRateClassification = Literal["regression", "improvement", "noise", "-"]


@dataclass(frozen=True)
class PassRatePair:
    """Baseline + current pass-rate counts for one element."""

    label: str
    baseline_passes: int
    baseline_iters: int
    current_passes: int
    current_iters: int


def classify_range(
    baseline_min: int,
    baseline_max: int,
    current_min: int,
    current_max: int,
) -> Classification:
    """Compare two score ranges; non-overlapping is signal, overlap is noise."""
    if current_max < baseline_min:
        return _REGRESSION
    if current_min > baseline_max:
        return _IMPROVEMENT
    return _NOISE


def classify_stdev_overlap(
    baseline_mean: float,
    baseline_stdev: float,
    current_mean: float,
    current_stdev: float,
    *,
    sigma_multiplier: float = 1.0,
) -> Classification:
    """Classify by whether the k-sigma bands around the means overlap.

    Regression: current's upper band sits below baseline's lower band.
    Improvement: current's lower band sits above baseline's upper band.
    Otherwise: bands overlap → noise. This is the primary verdict for
    ``iterations >= 3`` (where stdev is meaningful); ``classify_range`` remains
    the fallback for smaller samples.
    """
    current_upper = current_mean + sigma_multiplier * current_stdev
    current_lower = current_mean - sigma_multiplier * current_stdev
    baseline_upper = baseline_mean + sigma_multiplier * baseline_stdev
    baseline_lower = baseline_mean - sigma_multiplier * baseline_stdev
    if current_upper < baseline_lower:
        return _REGRESSION
    if current_lower > baseline_upper:
        return _IMPROVEMENT
    return _NOISE


def classify_pass_rate(pair: PassRatePair) -> PassRateClassification:
    """Classify a per-element pass-rate delta by whether it crosses the 50% line."""
    # Signal is a crossing of the strict-majority threshold: movements that stay
    # on the same side (e.g. 2/3 → 3/3) are noise — variance cannot flip majority.
    if pair.baseline_iters <= 0 or pair.current_iters <= 0:
        return "-"
    baseline_majority = 2 * pair.baseline_passes > pair.baseline_iters
    current_majority = 2 * pair.current_passes > pair.current_iters
    if baseline_majority and not current_majority:
        return _REGRESSION
    if current_majority and not baseline_majority:
        return _IMPROVEMENT
    return _NOISE


_LABEL_COL_WIDTH = 40
_KEY_MEAN = "mean_awarded"
_KEY_MIN = "min_awarded"
_KEY_MAX = "max_awarded"
_KEY_STDEV = "stdev_awarded"


def format_header(tag: str, aggregate: dict) -> str:
    """Format the baseline/current header line."""
    return "{0}: {1} iter={2}  mean={3:.2f}/{4}  stdev={5:.2f}  range=[{6}, {7}]".format(
        tag,
        aggregate["scenario_id"],
        aggregate["iterations"],
        aggregate[_KEY_MEAN],
        aggregate["total_base"],
        aggregate.get(_KEY_STDEV, float(0)),
        aggregate[_KEY_MIN],
        aggregate[_KEY_MAX],
    )


def format_scenario_classification(baseline: dict, current: dict) -> str:
    """Render the scenario-level classification banner."""
    verdict = classify_range(
        baseline[_KEY_MIN],
        baseline[_KEY_MAX],
        current[_KEY_MIN],
        current[_KEY_MAX],
    )
    return "Scenario verdict: {0}  (baseline={1:.2f} → current={2:.2f})".format(
        verdict,
        baseline[_KEY_MEAN],
        current[_KEY_MEAN],
    )


def _as_pair(baseline_rate: dict, current_rate: dict) -> PassRatePair:
    """Build the pass-rate pair from baseline + current element dicts."""
    return PassRatePair(
        label=current_rate["label"][:_LABEL_COL_WIDTH],
        baseline_passes=baseline_rate.get("passes", 0),
        baseline_iters=baseline_rate.get("iterations", 0),
        current_passes=current_rate["passes"],
        current_iters=current_rate["iterations"],
    )


def format_element_row(baseline_rate: dict, current_rate: dict) -> str:
    """Format one per-element pass-rate delta row."""
    pair = _as_pair(baseline_rate, current_rate)
    transition = "{0}/{1} → {2}/{3}".format(
        pair.baseline_passes,
        pair.baseline_iters,
        pair.current_passes,
        pair.current_iters,
    )
    return "{label:<40} {transition:>16} {marker:>12}".format(
        label=pair.label,
        transition=transition,
        marker=classify_pass_rate(pair),
    )


def format_table_header() -> str:
    """Format the per-element table header."""
    return "\n{0:<40} {1:>16} {2:>12}".format("element", "pass (base→cur)", "verdict")


def _load_report_payload(path: str) -> dict:
    """Read a JSON report from disk, raising a friendly error on miss."""
    file_path = Path(path)
    if not file_path.is_file():
        raise FileNotFoundError("Report not found: {0}".format(path))
    try:
        return json.loads(file_path.read_text(encoding="utf-8"))
    except json.JSONDecodeError as exc:
        raise ValueError("Report at {0} is not valid JSON: {1}".format(path, exc)) from exc


def _as_aggregate(payload: dict, path: str) -> dict:
    """Reject per-iteration JSON with a helpful message — compare is aggregate-only."""
    if "element_pass_rates" not in payload or "mean_awarded" not in payload:
        raise ValueError(
            "Report at {0} is a per-iteration artefact; pass the *_aggregate.json file".format(path),
        )
    return payload


def _write(line: str) -> None:
    sys.stdout.write("{0}\n".format(line))


def _print_compare_table(baseline: dict, current: dict) -> None:
    """Print the per-element pass-rate table."""
    _write(format_table_header())
    baseline_index = {rate["element_id"]: rate for rate in baseline["element_pass_rates"]}
    for current_rate in current["element_pass_rates"]:
        baseline_rate = baseline_index.get(current_rate["element_id"], {})
        _write(format_element_row(baseline_rate, current_rate))


def _print_bayes_verdict(baseline: dict, current: dict) -> None:
    """Print the graded Bayesian verdict beneath the frequentist banner.

    The jq-extracted aggregate carries no separate noise floor, so the baseline's
    own descriptive stdev stands in as the run-to-run noise scale.
    """
    verdict = verdict_for_scenario(
        baseline,
        current,
        noise_floor_stdev=baseline.get("stdev_awarded", float(0)),
    )
    for line in format_scenario_block(verdict):
        _write(line)


def compare_command(args: argparse.Namespace) -> int:
    """Execute the ``compare`` subcommand."""
    baseline = _as_aggregate(_load_report_payload(args.baseline), args.baseline)
    current = _as_aggregate(_load_report_payload(args.current), args.current)
    _write(format_header("Baseline", baseline))
    _write(format_header("Current ", current))
    _write(format_scenario_classification(baseline, current))
    _print_bayes_verdict(baseline, current)
    _print_compare_table(baseline, current)
    return 0
