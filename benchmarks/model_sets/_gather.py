"""Filesystem gathering for the cross-set comparison: archive filename patterns, per-set score model, loaders.

Locates aggregate / per-iteration JSONs by (set, scenario) and builds a :class:`SetScore` from either shape.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path


_SET_AGG_RE = re.compile(
    r"^set-(?P<set>[^_]+)__\d{4}-\d{2}-\d{2}T[\d-]+_[0-9a-f]+_(?P<sid>.+)_aggregate\.json$",
)
_SET_ITER_RE = re.compile(
    r"^set-(?P<set>[^_]+)__\d{4}-\d{2}-\d{2}T[\d-]+_[0-9a-f]+_(?P<sid>.+)_iter(?P<iter>\d+)\.json$",
)
_BASE_AGG_RE = re.compile(
    r"^\d{4}-\d{2}-\d{2}T[\d-]+_[0-9a-f]+_(?P<sid>.+)_aggregate\.json$",
)


def _matches_set(match: re.Match[str] | None, set_name: str, scenario_id: str) -> bool:
    if match is None:
        return False
    if match.group("set") != set_name:
        return False
    return match.group("sid") == scenario_id


def is_baseline_aggregate(name: str, scenario_id: str) -> bool:
    """True if ``name`` is an untagged (baseline) aggregate file for ``scenario_id``."""
    match = _BASE_AGG_RE.match(name)
    return match is not None and match.group("sid") == scenario_id


def is_set_aggregate(name: str, set_name: str, scenario_id: str) -> bool:
    """True if ``name`` is the per-set aggregate file for (set, scenario)."""
    return _matches_set(_SET_AGG_RE.match(name), set_name, scenario_id)


def is_set_iter(name: str, set_name: str, scenario_id: str) -> bool:
    """True if ``name`` is a per-iteration file for (set, scenario)."""
    return _matches_set(_SET_ITER_RE.match(name), set_name, scenario_id)


_ZERO = float(0)


@dataclass(frozen=True)
class SetScore:
    """A single (set, scenario) score, sourced from aggregate or per-iter JSONs."""

    iterations: int
    total_base: int
    iteration_totals: tuple[int, ...]
    engine_models: dict[str, str]

    @property
    def mean(self) -> float:
        if not self.iteration_totals:
            return _ZERO
        return sum(self.iteration_totals) / len(self.iteration_totals)


def from_aggregate(payload: dict, engine_models: dict[str, str]) -> SetScore:
    """Build a :class:`SetScore` from an aggregate JSON payload.

    ``engine_models`` is passed in because aggregate files do not carry it
    today (only per-iteration JSONs do); callers source it from a sibling
    iter file when available. Required payload keys (``iteration_totals``,
    ``total_base``) raise :class:`KeyError` if missing — silently
    substituting zero would mask a malformed archive as a bad score.
    """
    totals = tuple(payload["iteration_totals"])
    return SetScore(
        iterations=payload.get("iterations", len(totals)),
        total_base=payload["total_base"],
        iteration_totals=totals,
        engine_models=engine_models,
    )


def from_iters(iter_payloads: list[dict]) -> SetScore:
    """Build a :class:`SetScore` from one or more per-iteration JSON payloads.

    Required keys (``total_awarded`` per iter, ``total_base`` on the head)
    raise :class:`KeyError` rather than silently scoring 0.
    """
    totals = tuple(payload["total_awarded"] for payload in iter_payloads)
    head = iter_payloads[0]
    return SetScore(
        iterations=len(iter_payloads),
        total_base=head["total_base"],
        iteration_totals=totals,
        engine_models=head.get("engine_models", {}),
    )


_BASELINE_LABEL = "baseline"


def _load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


def _engine_models_seed(iter_paths: list[Path]) -> dict[str, str]:
    if not iter_paths:
        return {}
    return _load(iter_paths[0]).get("engine_models", {})


def _baseline_score(results_dir: Path, scenario_id: str) -> SetScore | None:
    matches = [path for path in results_dir.iterdir() if is_baseline_aggregate(path.name, scenario_id)]
    if not matches:
        return None
    latest = max(matches, key=lambda path: path.name)
    return from_aggregate(_load(latest), engine_models={})


def _set_score(results_dir: Path, set_name: str, scenario_id: str) -> SetScore | None:
    aggregate_path: Path | None = None
    iter_paths: list[Path] = []
    for path in results_dir.iterdir():
        if is_set_aggregate(path.name, set_name, scenario_id):
            aggregate_path = path
        elif is_set_iter(path.name, set_name, scenario_id):
            iter_paths.append(path)
    iter_paths.sort()
    if aggregate_path is not None:
        models = _engine_models_seed(iter_paths)
        return from_aggregate(_load(aggregate_path), engine_models=models)
    if iter_paths:
        payloads = [_load(iter_path) for iter_path in iter_paths]
        return from_iters(payloads)
    return None


def gather(results_dir: Path, set_name: str, scenario_id: str) -> SetScore | None:
    """Return the score for one (set, scenario) pair, or ``None`` if absent."""
    if set_name == _BASELINE_LABEL:
        return _baseline_score(results_dir, scenario_id)
    return _set_score(results_dir, set_name, scenario_id)
