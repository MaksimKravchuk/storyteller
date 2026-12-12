"""Unit tests for drift detection: ``_pct_change``, ``DriftRow``, and the drift table helpers.

All tests use synthetic data only — no LLM calls, no filesystem access.
"""

from __future__ import annotations

import pytest

from benchmarks.cli._calibrate import (
    DriftRow,
    _DRIFT_THRESHOLD,
    _pct_change,
    compute_drift_table,
    format_drift_table,
    has_drift_alert,
)
from benchmarks.cli._calibrate_io import CalibrationEntry, CalibrationResult
from benchmarks.harness.types import ScenarioAggregate

_STDEV_LOW = 2.0
_STDEV_HIGH = 3.0
_STDEV_MUCH_HIGHER = 4.0
_STDEV_SAME = 5.0
_STDEV_NEAR = 2.4
_STDEV_NEAR_PCT = 0.2
_STDEV_TABLE_NEAR = 1.1
_PCT_HALF = 0.5
_PCT_FULL = 1.0
_PCT_NEG = -0.75
_PCT_TENTH = 0.1
_ENTRY_MEAN = 10.0
_AGGREGATE_MEAN = 70.0
_AGGREGATE_MAX = 80
_SCENARIO_A = "scene_a"
_SCENARIO_B = "scene_b"
_SCENARIO_BOTH = "scene_both"
_SCENARIO_SINGLE = "single_scenario"


def _make_entry(stdev: float) -> CalibrationEntry:
    return CalibrationEntry(
        mean=_ENTRY_MEAN,
        stdev=stdev,
        iterations=5,
        engine_git_sha="abc123",
        models={},
    )


def _make_result(scenario_id: str, stdev: float) -> CalibrationResult:
    aggregate = ScenarioAggregate(
        scenario_id=scenario_id,
        scenario_label=scenario_id,
        iterations=5,
        total_base=100,
        mean_awarded=_AGGREGATE_MEAN,
        min_awarded=60,
        max_awarded=_AGGREGATE_MAX,
        element_pass_rates=[],
        iteration_totals=[70, 70, 70, 70, 70],
        stdev_awarded=stdev,
    )
    return CalibrationResult(
        scenario_id=scenario_id,
        aggregate=aggregate,
        engine_git_sha="def456",
        engine_models={},
    )


def _row(old: float, new: float, pct: float, scenario_id: str = _SCENARIO_SINGLE) -> DriftRow:
    return DriftRow(scenario_id=scenario_id, stdev_old=old, stdev_new=new, pct_change=pct)


_NO_DRIFT_ROW = _row(1.0, _STDEV_TABLE_NEAR, _PCT_TENTH)
_DRIFT_ROW = _row(1.0, _STDEV_LOW, _PCT_FULL, _SCENARIO_A)


@pytest.mark.parametrize(
    ("old", "new", "expected"),
    [
        pytest.param(_STDEV_LOW, _STDEV_HIGH, _PCT_HALF, id="increase"),
        pytest.param(_STDEV_MUCH_HIGHER, _STDEV_LOW, -_PCT_HALF, id="decrease"),
        pytest.param(_STDEV_SAME, _STDEV_SAME, 0, id="no_change"),
        pytest.param(0, _STDEV_HIGH, 0, id="zero_old_returns_zero"),
    ],
)
def test_pct_change(old: float, new: float, expected: float) -> None:
    assert _pct_change(old, new) == pytest.approx(expected)


@pytest.mark.parametrize(
    ("row", "expected"),
    [
        pytest.param(_row(_STDEV_LOW, _STDEV_HIGH, _DRIFT_THRESHOLD), True, id="exact_threshold"),
        pytest.param(_row(1.0, _STDEV_LOW, _PCT_FULL), True, id="above_threshold"),
        pytest.param(_row(_STDEV_LOW, _STDEV_NEAR, _STDEV_NEAR_PCT), False, id="below_threshold"),
        pytest.param(_row(_STDEV_MUCH_HIGHER, 1.0, _PCT_NEG), True, id="negative_direction"),
    ],
)
def test_drift_row_drifted(row: DriftRow, expected: bool) -> None:
    assert row.drifted is expected


class TestComputeDriftTable:
    """Tests for ``compute_drift_table``."""

    def test_basic(self):
        old = {_SCENARIO_A: _make_entry(stdev=_STDEV_LOW)}
        rows = compute_drift_table(old, [_make_result(_SCENARIO_A, stdev=_STDEV_HIGH)])
        assert len(rows) == 1
        row = rows[0]
        assert row.scenario_id == _SCENARIO_A
        assert row.stdev_old == pytest.approx(_STDEV_LOW)
        assert row.stdev_new == pytest.approx(_STDEV_HIGH)
        assert row.pct_change == pytest.approx(_PCT_HALF)

    def test_skips_new_only(self):
        rows = compute_drift_table({}, [_make_result("brand_new", stdev=1.0)])
        assert rows == []

    def test_multiple_scenarios(self):
        old = {
            _SCENARIO_A: _make_entry(stdev=_STDEV_LOW),
            _SCENARIO_B: _make_entry(stdev=_STDEV_MUCH_HIGHER),
        }
        new = [_make_result(_SCENARIO_A, stdev=_STDEV_LOW), _make_result(_SCENARIO_B, stdev=_STDEV_LOW)]
        rows = compute_drift_table(old, new)
        assert len(rows) == 2
        assert {row.scenario_id for row in rows} == {_SCENARIO_A, _SCENARIO_B}

    def test_old_only_not_included(self):
        old = {"old_only": _make_entry(_STDEV_LOW), _SCENARIO_BOTH: _make_entry(_STDEV_LOW)}
        rows = compute_drift_table(old, [_make_result(_SCENARIO_BOTH, stdev=_STDEV_LOW)])
        assert len(rows) == 1
        assert rows[0].scenario_id == _SCENARIO_BOTH


@pytest.mark.parametrize(
    ("rows", "expected"),
    [
        pytest.param([_NO_DRIFT_ROW, _row(1.0, _STDEV_LOW, _PCT_FULL, _SCENARIO_B)], True, id="any_drifted"),
        pytest.param([_NO_DRIFT_ROW], False, id="none_drifted"),
        pytest.param([], False, id="empty"),
    ],
)
def test_has_drift_alert(rows: list[DriftRow], expected: bool) -> None:
    assert has_drift_alert(rows) is expected


@pytest.mark.parametrize(
    ("rows", "expected_fragment"),
    [
        pytest.param([], "no prior calibration data", id="empty_returns_message"),
        pytest.param([_DRIFT_ROW], "YES", id="alert_yes_on_drift"),
        pytest.param([_NO_DRIFT_ROW], " no", id="alert_no_on_no_drift"),
    ],
)
def test_format_drift_table_contains(rows: list[DriftRow], expected_fragment: str) -> None:
    assert expected_fragment in format_drift_table(rows)


def test_format_drift_table_header_columns():
    output = format_drift_table([_DRIFT_ROW])
    assert "scenario" in output
    assert "stdev_old" in output
    assert "stdev_new" in output
    assert "pct_change" in output


def test_format_drift_table_ends_with_newline():
    assert format_drift_table([_row(1.0, 1.0, 0)]).endswith("\n")
