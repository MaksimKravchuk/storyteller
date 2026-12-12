"""Implementation of the ``benchmarks golden-update`` subcommand.

Runs the scenario script to capture narration and writes ``benchmarks/golden/<scenario>.json``.
Hits paid provider APIs, so tests mock the runner.
"""

from __future__ import annotations

import argparse
import sys

from benchmarks.harness.archive import current_git_sha, engine_model_summary
from benchmarks.harness.golden import write_golden_snapshot
from benchmarks.harness._run_execution import _run_script
from benchmarks.scenarios._registry import get_scenario
from config import load_config


def _unknown_scenario(exc: KeyError) -> int:
    """Render registry validation failures as CLI usage errors."""
    message = exc.args[0] if exc.args else str(exc)
    sys.stderr.write("{0}\n".format(message))
    return 2


async def golden_update_command(args: argparse.Namespace) -> int:
    """Execute the ``golden-update`` subcommand."""
    try:
        scenario = get_scenario(args.scenario_id)
    except KeyError as exc:
        return _unknown_scenario(exc)
    cfg = load_config()
    captured_turns, _ = await _run_script(scenario, cfg)
    path = write_golden_snapshot(
        scenario,
        captured_turns,
        engine_git_sha=current_git_sha(),
        engine_models=engine_model_summary(cfg),
    )
    sys.stdout.write("Golden updated {0} → {1}\n".format(scenario.id, path))
    sys.stdout.write("Open a PR titled `baseline: {0}` after reviewing the narration diff.\n".format(scenario.id))
    return 0
