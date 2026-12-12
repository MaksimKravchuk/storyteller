"""Implementation of the ``benchmarks reliability-report`` subcommand.

Walks per-iteration ``benchmarks/results/*.json`` archives, sums the
``reliability_counts`` blobs by ``(agent, event_type)``, and prints a
plain-text table. Aggregate ``*_aggregate.json`` files are skipped — they don't
carry the per-iteration counter shape.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path
from typing import Any, Iterable

from benchmarks.cli._result_files import iter_iteration_files, load_per_iteration_payload


_PATH_NOT_FOUND_EXIT_CODE = 2

_CounterKey = tuple[str, str]
_CounterMap = dict[_CounterKey, int]
_PayloadCell = tuple[_CounterKey, int]
_Row = tuple[str, ...]


def _iter_payload_cells(payload: dict[str, Any]) -> Iterable[_PayloadCell]:
    """Yield one ``((agent, event_type), count)`` cell per blob entry."""
    blob = payload.get("reliability_counts") or {}
    for agent, by_event in blob.items():
        if not isinstance(by_event, dict):
            continue
        for event_type, count in by_event.items():
            yield (agent, event_type), int(count)


def _accumulate(counters: _CounterMap, payload: dict[str, Any]) -> None:
    """Fold one iteration's ``reliability_counts`` blob into ``counters``."""
    for key, count in _iter_payload_cells(payload):
        counters[key] = counters.get(key, 0) + count


def aggregate_counts(root: Path) -> _CounterMap:
    """Walk ``root`` and return summed ``(agent, event_type) -> count`` counters."""
    counters: _CounterMap = {}
    for candidate in iter_iteration_files(root):
        payload = load_per_iteration_payload(candidate)
        if payload is not None:
            _accumulate(counters, payload)
    return counters


def reliability_report_command(args: argparse.Namespace) -> int:
    """Execute the ``reliability-report`` subcommand."""
    target = Path(args.path)
    if not target.exists():
        sys.stderr.write("Path not found: {0}\n".format(target))
        return _PATH_NOT_FOUND_EXIT_CODE
    counters = aggregate_counts(target)
    sys.stdout.write("{0}\n".format(format_table(counters)))
    return 0


_HEADER_ROW: _Row = ("agent", "event_type", "count")
_TABLE_PADDING = 2
_EMPTY_LINE = "(no reliability counters found)"


def _row_format(widths: list[int]) -> str:
    """Build the ``str.format`` template padding the agent and event columns, right-aligning the count."""
    agent, event, count = widths
    return "{{0:<{0}}}{{1:<{1}}}{{2:>{2}}}".format(agent + _TABLE_PADDING, event + _TABLE_PADDING, count)


def _counter_rows(counters: _CounterMap) -> list[_Row]:
    """Sort and stringify counters into ``(agent, event_type, count)`` rows."""
    ordered = sorted(counters.items())
    return [(*key, str(count)) for key, count in ordered]


def format_table(counters: _CounterMap) -> str:
    """Render the per-``(agent, event_type)`` counter table as a string."""
    if not counters:
        return _EMPTY_LINE
    rows = [_HEADER_ROW, *_counter_rows(counters)]
    columns = zip(*rows, strict=True)
    widths = [max(map(len, column)) for column in columns]
    rows.insert(1, tuple("-" * width for width in widths))
    row_format = _row_format(widths)
    lines = [row_format.format(*row) for row in rows]
    return "\n".join(lines)
