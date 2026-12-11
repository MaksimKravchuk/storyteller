"""Argparse configuration for the benchmarks CLI: validators, ``run``/``compare`` parsers and the extra subcommands."""

from __future__ import annotations

import argparse


_DEFAULT_ITERATIONS = 3


def parse_args(argv: list[str]) -> argparse.Namespace:
    """Parse the ``benchmarks`` CLI invocation."""
    parser = argparse.ArgumentParser(
        prog="benchmarks",
        description="Run deterministic narration benchmarks for the Storyteller engine.",
    )
    sub = parser.add_subparsers(dest="command", required=True)
    _register_run_parser(sub)
    _register_compare_parser(sub)
    _register_bayes_report_parser(sub)
    register_extra_subcommands(sub)
    return parser.parse_args(argv)


def _register_bayes_report_parser(sub: argparse._SubParsersAction) -> None:
    """Register the ``bayes-report`` subcommand."""
    bayes_cmd = sub.add_parser(
        "bayes-report",
        help="Graded Bayesian verdicts + portfolio bias vs pinned baselines (offline).",
    )
    bayes_cmd.add_argument(
        "results",
        type=str,
        help="Directory of current *_aggregate.json files to score against pinned baselines.",
    )
    bayes_cmd.add_argument(
        "--rope",
        type=non_negative_float,
        default=None,
        help="Region-of-practical-equivalence half-width in score points (default 0.5).",
    )


def _register_run_parser(sub: argparse._SubParsersAction) -> None:
    """Register the ``run`` subcommand."""
    run_cmd = sub.add_parser("run", help="Run one or more benchmark scenarios.")
    run_cmd.add_argument(
        "--scenario",
        action="append",
        default=None,
        help="Scenario id (repeatable). Omit to run every registered scenario.",
    )
    run_cmd.add_argument(
        "--iterations",
        type=positive_int,
        default=_DEFAULT_ITERATIONS,
        help="Number of iterations per scenario (default {0}).".format(_DEFAULT_ITERATIONS),
    )
    run_cmd.add_argument(
        "--judges",
        type=str,
        default=None,
        help="Comma-separated override list of judge aliases / model ids.",
    )
    run_cmd.add_argument(
        "--max-judges",
        type=int,
        default=None,
        help="Cap panel size (defaults to harness-wide maximum).",
    )
    run_cmd.add_argument(
        "--no-compare",
        action="store_true",
        help="Skip the auto-compare against pinned baselines (always exits 0).",
    )
    run_cmd.add_argument(
        "--update-baselines-on-improvement",
        action="store_true",
        help="Ratchet pinned baseline forward when improvement > 2 * noise_floor_stdev.",
    )


def _register_compare_parser(sub: argparse._SubParsersAction) -> None:
    """Register the ``compare`` subcommand."""
    compare_cmd = sub.add_parser("compare", help="Diff two archived aggregate reports.")
    compare_cmd.add_argument("baseline", type=str, help="Path to the baseline aggregate JSON report.")
    compare_cmd.add_argument("current", type=str, help="Path to the new aggregate JSON report.")


_DEFAULT_CALIBRATE_ITERATIONS = 5


def register_extra_subcommands(sub: argparse._SubParsersAction) -> None:
    """Register pin, baselines, calibrate, reliability-report, narration-diff, pr-comment subcommands."""
    _register_pin_parser(sub)
    golden_cmd = sub.add_parser(
        "golden-update",
        help="Capture a scenario's narrator output as benchmarks/golden/<scenario>.json.",
    )
    golden_cmd.add_argument("scenario_id", type=str, help="Scenario id to update golden narration for.")
    _register_baselines_parser(sub)
    _register_calibrate_parser(sub)
    _register_reliability_report_parser(sub)
    _register_narration_diff_parser(sub)
    _register_pr_comment_parser(sub)


def _register_pin_parser(sub: argparse._SubParsersAction) -> None:
    """Register the ``pin`` subcommand."""
    pin_cmd = sub.add_parser("pin", help="Pin an aggregate as the canonical baseline for a scenario.")
    pin_cmd.add_argument("scenario_id", type=str, help="Scenario id to pin a baseline for.")
    pin_cmd.add_argument(
        "--from",
        dest="from_path",
        type=str,
        required=True,
        help="Path to the aggregate JSON to copy into the baselines directory.",
    )


def _register_baselines_parser(sub: argparse._SubParsersAction) -> None:
    """Register the ``baselines`` subcommand."""
    baselines_cmd = sub.add_parser("baselines", help="Inspect pinned baselines.")
    baselines_sub = baselines_cmd.add_subparsers(dest="baselines_action", required=True)
    baselines_sub.add_parser("list", help="List scenarios that have a pinned baseline.")


def _register_calibrate_parser(sub: argparse._SubParsersAction) -> None:
    """Register the ``calibrate`` subcommand."""
    calibrate_cmd = sub.add_parser(
        "calibrate",
        help="Run N iterations per scenario and write a noise-floor calibration file.",
    )
    calibrate_cmd.add_argument(
        "--scenario",
        action="append",
        default=None,
        help="Scenario id (repeatable). Omit to calibrate every registered scenario.",
    )
    calibrate_cmd.add_argument(
        "--iterations",
        type=positive_int,
        default=_DEFAULT_CALIBRATE_ITERATIONS,
        help="Iterations per scenario (default {0}).".format(_DEFAULT_CALIBRATE_ITERATIONS),
    )
    calibrate_cmd.add_argument(
        "--judges",
        type=str,
        default=None,
        help="Comma-separated override list of judge aliases / model ids.",
    )
    calibrate_cmd.add_argument(
        "--max-judges",
        type=int,
        default=None,
        help="Cap panel size (defaults to harness-wide maximum).",
    )
    calibrate_cmd.add_argument(
        "--compare-to-baselines",
        action="store_true",
        default=False,
        help=(
            "After calibrating, compare new stdev values against the previous "
            ".calibration.json and print a drift table. Exits with code 1 when "
            "any scenario drifts >=50%%."
        ),
    )


def _register_reliability_report_parser(sub: argparse._SubParsersAction) -> None:
    """Register the ``reliability-report`` subcommand."""
    reliability_cmd = sub.add_parser(
        "reliability-report",
        help="Tabulate silent fallbacks + validation retries across per-iteration archives.",
    )
    reliability_cmd.add_argument(
        "path",
        type=str,
        help="Per-iteration JSON archive file or directory containing one or more.",
    )


def _register_narration_diff_parser(sub: argparse._SubParsersAction) -> None:
    """Register the ``narration-diff`` subcommand."""
    narration_cmd = sub.add_parser(
        "narration-diff",
        help="Render a markdown narration diff between two result directories.",
    )
    narration_cmd.add_argument(
        "previous",
        type=str,
        help="Directory of previous-version per-iteration result JSONs.",
    )
    narration_cmd.add_argument(
        "current",
        type=str,
        help="Directory of current-version per-iteration result JSONs.",
    )


def _register_pr_comment_parser(sub: argparse._SubParsersAction) -> None:
    """Register the ``pr-comment`` subcommand."""
    pr_cmd = sub.add_parser(
        "pr-comment",
        help="Render the advisory benchmark PR comment (headline, summary table, narration) as markdown.",
    )
    pr_cmd.add_argument(
        "results",
        type=str,
        help="Directory of current *_aggregate.json + per-iteration result JSONs.",
    )
    pr_cmd.add_argument(
        "--previous",
        type=str,
        default="",
        help="Directory of previous-main per-iteration content for the narration diff.",
    )
    pr_cmd.add_argument(
        "--rope",
        type=non_negative_float,
        default=None,
        help="Region-of-practical-equivalence half-width in score points (default 0.5).",
    )


def positive_int(raw: str) -> int:
    """Argparse type for ``--iterations``: reject zero and negative values."""
    try:
        candidate = int(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("iterations must be an integer, got {0!r}".format(raw)) from exc
    if candidate < 1:
        raise argparse.ArgumentTypeError("iterations must be >= 1, got {0}".format(candidate))
    return candidate


def non_negative_float(raw: str) -> float:
    """Argparse type for ``--rope``: reject negative widths."""
    try:
        candidate = float(raw)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("rope must be a number, got {0!r}".format(raw)) from exc
    if candidate < 0:
        raise argparse.ArgumentTypeError("rope must be >= 0, got {0}".format(candidate))
    return candidate
