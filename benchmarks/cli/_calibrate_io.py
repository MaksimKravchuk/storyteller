"""Read/write helpers for ``benchmarks/baselines/.calibration.json`` and the calibration persist step.

Kept apart from :mod:`benchmarks.cli._calibrate` so the ``pin`` subcommand can read calibration data without
importing the runner-heavy command module.
"""

from __future__ import annotations

import json
import sys
from dataclasses import dataclass
from pathlib import Path

from benchmarks.harness import baselines
from benchmarks.harness.types import ScenarioAggregate


_CALIBRATION_FILENAME = ".calibration.json"
_ENCODING = "utf-8"


@dataclass(frozen=True)
class CalibrationEntry:
    """Per-scenario calibration record: mean, stdev, iterations, engine pins."""

    mean: float
    stdev: float
    iterations: int
    engine_git_sha: str
    models: dict[str, str]


def calibration_path() -> Path:
    """Return the canonical calibration JSON path under ``benchmarks/baselines/``."""
    return baselines.baselines_dir() / _CALIBRATION_FILENAME


def write_calibration(entries: dict[str, CalibrationEntry]) -> Path:
    """Serialise ``entries`` to the calibration JSON, returning its path."""
    payload = {
        scenario_id: {
            "mean": entry.mean,
            "stdev": entry.stdev,
            "iterations": entry.iterations,
            "engine_git_sha": entry.engine_git_sha,
            "models": dict(entry.models),
        }
        for scenario_id, entry in entries.items()
    }
    path = calibration_path()
    path.write_text(
        json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False),
        encoding=_ENCODING,
    )
    return path


def read_calibration() -> dict[str, CalibrationEntry]:
    """Read the calibration JSON; return ``{}`` when absent."""
    path = calibration_path()
    if not path.is_file():
        return {}
    payload = json.loads(path.read_text(encoding=_ENCODING))
    return {
        scenario_id: CalibrationEntry(
            mean=entry["mean"],
            stdev=entry["stdev"],
            iterations=entry["iterations"],
            engine_git_sha=entry.get("engine_git_sha", ""),
            models=dict(entry.get("models", {})),
        )
        for scenario_id, entry in payload.items()
    }


def read_calibration_for(scenario_id: str) -> CalibrationEntry | None:
    """Return the calibration entry for one scenario, or ``None`` when absent."""
    return read_calibration().get(scenario_id)


_HIGH_NOISE_RATIO = 0.15
_HIGH_NOISE_RECOMMENDATION = 10
_WARNING_LINE = (
    "warning: scenario {0!r} has high noise (stdev={1:.2f} > 0.15 * total_base={2}); "
    "recommend recalibrating with --iterations {3}\n"
)


@dataclass(frozen=True)
class CalibrationResult:
    """One scenario's calibration outcome: aggregate + engine pins."""

    scenario_id: str
    aggregate: ScenarioAggregate
    engine_git_sha: str
    engine_models: dict[str, str]


def _entries_for(calibration_results: list[CalibrationResult]) -> dict[str, CalibrationEntry]:
    """Adapt :class:`CalibrationResult` records into :class:`CalibrationEntry` rows."""
    return {
        record.scenario_id: CalibrationEntry(
            mean=record.aggregate.mean_awarded,
            stdev=record.aggregate.stdev_awarded,
            iterations=record.aggregate.iterations,
            engine_git_sha=record.engine_git_sha,
            models=dict(record.engine_models),
        )
        for record in calibration_results
    }


def _is_high_noise(aggregate: ScenarioAggregate) -> bool:
    """Return ``True`` when stdev exceeds 15% of the scenario's total base."""
    if aggregate.total_base <= 0:
        return False
    return aggregate.stdev_awarded > _HIGH_NOISE_RATIO * aggregate.total_base


def _emit_high_noise_warnings(calibration_results: list[CalibrationResult]) -> None:
    """Print one warning per scenario whose stdev exceeds the high-noise threshold."""
    for record in calibration_results:
        if not _is_high_noise(record.aggregate):
            continue
        sys.stdout.write(
            _WARNING_LINE.format(
                record.scenario_id,
                record.aggregate.stdev_awarded,
                record.aggregate.total_base,
                _HIGH_NOISE_RECOMMENDATION,
            ),
        )


def persist_calibration(calibration_results: list[CalibrationResult]) -> None:
    """Write the calibration JSON + emit user-facing warnings."""
    path = write_calibration(_entries_for(calibration_results))
    sys.stdout.write("Wrote calibration to {0}\n".format(path))
    _emit_high_noise_warnings(calibration_results)
