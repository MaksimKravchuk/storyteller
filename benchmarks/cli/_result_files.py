"""Readers for ``benchmarks/results`` archives, plus the one-line stdout writer the report subcommands share.

Per-iteration archives and ``*_aggregate.json`` siblings share one directory but differ in shape; this module owns
the walk so every subcommand agrees on which is which. ``reliability-report`` and ``narration-diff`` consume the
per-iteration files; ``bayes-report`` and ``pr-comment`` consume the aggregates.
"""

from __future__ import annotations

import json
import sys
from collections import OrderedDict
from pathlib import Path
from typing import Any, Iterable


_AGGREGATE_SUFFIX = "_aggregate.json"
_AGGREGATE_KEY = "element_pass_rates"


def write_line(line: str) -> None:
    """Write ``line`` plus a newline to stdout."""
    sys.stdout.write("{0}\n".format(line))


def iter_iteration_files(root: Path) -> Iterable[Path]:
    """Yield every per-iteration JSON archive under ``root``.

    Accepts either a single JSON file or a directory; in the directory case,
    ``*_aggregate.json`` siblings are excluded so the aggregate's different
    shape never reaches the per-iteration parser.
    """
    if root.is_file():
        yield root
        return
    for candidate in sorted(root.glob("*.json")):
        if not candidate.name.endswith(_AGGREGATE_SUFFIX):
            yield candidate


def load_per_iteration_payload(path: Path) -> dict[str, Any] | None:
    """Return the JSON payload if it looks like a per-iteration archive.

    Aggregate archives carry ``element_pass_rates`` at top level — we skip
    those defensively so a mixed directory still parses correctly.
    """
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict) or _AGGREGATE_KEY in raw:
        return None
    return raw


def latest_aggregates(results_dir: Path) -> list[dict]:
    """One aggregate dict per scenario_id — the last in sorted order wins.

    An archive directory can hold several aggregate files for the same scenario
    (multiple runs); deduplicating here keeps a portfolio posterior from
    double-counting history.
    """
    by_scenario: OrderedDict[str, dict] = OrderedDict()
    for path in sorted(results_dir.glob("*{0}".format(_AGGREGATE_SUFFIX))):
        payload = json.loads(path.read_text(encoding="utf-8"))
        by_scenario[payload["scenario_id"]] = payload
    return list(by_scenario.values())
