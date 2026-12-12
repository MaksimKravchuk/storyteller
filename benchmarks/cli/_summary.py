"""Run output: group per-iteration reports into archived aggregates, then render the summary table."""

from __future__ import annotations

import sys
from collections import OrderedDict

from benchmarks.harness.aggregate import aggregate_reports
from benchmarks.harness.aggregate_archive import write_aggregate
from benchmarks.harness.types import ElementPassRate, ScenarioAggregate, ScenarioReport


_AGGREGATE_LINE = "[{0}] aggregate over {1} iter(s): mean={2:.1f} range=[{3}, {4}] — wrote {5}"


def _group_by_scenario(reports: list[ScenarioReport]) -> OrderedDict[str, list[ScenarioReport]]:
    """Group per-iteration reports by scenario id, preserving first-seen order."""
    grouped: OrderedDict[str, list[ScenarioReport]] = OrderedDict()
    for report in reports:
        grouped.setdefault(report.scenario_id, []).append(report)
    return grouped


def _archive_and_log(scenario_reports: list[ScenarioReport], sha: str) -> ScenarioAggregate:
    """Aggregate one scenario, write its archive pair, log the summary line."""
    aggregate = aggregate_reports(scenario_reports)
    _, md_path = write_aggregate(
        aggregate,
        sha,
        engine_models=dict(scenario_reports[0].engine_models),
    )
    sys.stdout.write(
        _AGGREGATE_LINE.format(
            aggregate.scenario_id,
            aggregate.iterations,
            aggregate.mean_awarded,
            aggregate.min_awarded,
            aggregate.max_awarded,
            md_path,
        )
        + "\n",
    )
    return aggregate


def finalise_aggregates(
    reports: list[ScenarioReport],
    sha: str,
) -> list[ScenarioAggregate]:
    """Aggregate per-scenario, archive the aggregates, and return them in order."""
    return [_archive_and_log(scenario_reports, sha) for scenario_reports in _group_by_scenario(reports).values()]


_LABEL_COL_WIDTH = 40
_HEADER_FMT = "{0:<40} {1:>5} {2:>8} {3:>10}"
_ROW_FMT = "{0:<40} {1:>5} {2:>8} {3:>10}"


def _write(line: str) -> None:
    sys.stdout.write("{0}\n".format(line))


def _percent(awarded: float, base: int) -> int:
    """Render a 0–100 percentage without divide-by-zero."""
    if base == 0:
        return 0
    return round(100 * awarded / base)


def _format_mean_cell(aggregate: ScenarioAggregate) -> str:
    """Format the ``mean/base (pct%)`` cell."""
    return "{0:.1f}/{1} ({2}%)".format(
        aggregate.mean_awarded,
        aggregate.total_base,
        _percent(aggregate.mean_awarded, aggregate.total_base),
    )


def _format_range_cell(aggregate: ScenarioAggregate) -> str:
    """Format the ``[min, max]`` cell."""
    return "[{0}, {1}]".format(aggregate.min_awarded, aggregate.max_awarded)


def _format_aggregate_row(aggregate: ScenarioAggregate) -> str:
    """Format one aggregate summary row."""
    label = aggregate.scenario_id[:_LABEL_COL_WIDTH]
    return _ROW_FMT.format(
        label,
        aggregate.iterations,
        _format_range_cell(aggregate),
        _format_mean_cell(aggregate),
    )


def _format_element_line(scenario_id: str, pass_rate: ElementPassRate) -> str:
    """Format one per-element pass-rate line."""
    return "  [{0}] {1}: {2}/{3}".format(
        scenario_id,
        pass_rate.label,
        pass_rate.passes,
        pass_rate.iterations,
    )


def print_summary_table(aggregates: list[ScenarioAggregate]) -> None:
    """Print the run summary as a compact aggregate table."""
    if not aggregates:
        _write("(no scenarios run)")
        return
    _write("\n=== Summary (mean over N iterations) ===")
    _write(_HEADER_FMT.format("scenario", "iters", "range", "mean"))
    for aggregate in aggregates:
        _write(_format_aggregate_row(aggregate))
    _write("\n=== Per-element pass rates ===")
    for aggregate in aggregates:
        for pass_rate in aggregate.element_pass_rates:
            _write(_format_element_line(aggregate.scenario_id, pass_rate))
