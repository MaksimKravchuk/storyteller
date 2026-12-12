"""Top-level command dispatcher: argv parsing plus the sync / async subcommand dispatch maps."""

from __future__ import annotations

import argparse
import asyncio
import sys
from types import MappingProxyType
from typing import Any, Callable, Coroutine, Mapping

from loguru import logger

from benchmarks.cli import _baselines, _bayes_report, _calibrate, _compare, _golden_update, _narration_diff, _run
from benchmarks.cli._args import parse_args
from benchmarks.cli._pr_comment import pr_comment_command
from benchmarks.cli._reliability_report import reliability_report_command
from log_scrubbing import LOGURU_DIAGNOSE_ENABLED, scrub_log_record

_UNKNOWN_COMMAND_EXIT_CODE = 2

AsyncHandler = Callable[[argparse.Namespace], Coroutine[Any, Any, int]]
SyncHandler = Callable[[argparse.Namespace], int]

ASYNC_COMMANDS: Mapping[str, AsyncHandler] = MappingProxyType(
    {
        "run": _run.run_command,
        "calibrate": _calibrate.calibrate_command,
        "golden-update": _golden_update.golden_update_command,
    },
)

SYNC_COMMANDS: Mapping[str, SyncHandler] = MappingProxyType(
    {
        "compare": _compare.compare_command,
        "pin": _baselines.pin_command,
        "baselines": _baselines.baselines_command,
        "reliability-report": reliability_report_command,
        "narration-diff": _narration_diff.narration_diff_command,
        "bayes-report": _bayes_report.bayes_report_command,
        "pr-comment": pr_comment_command,
    },
)


def _argv_for(argv: list[str] | None) -> list[str]:
    """Pick the argv list to parse, falling back to ``sys.argv``."""
    if argv is None:
        return sys.argv[1:]
    return list(argv)


def main(argv: list[str] | None = None) -> int:
    """CLI entry point — dispatch on the parsed subcommand."""
    # CI logs are public: loguru's default diagnose sink would print Config (API keys) in tracebacks.
    logger.configure(
        handlers=[{"sink": sys.stderr, "level": "DEBUG", "diagnose": LOGURU_DIAGNOSE_ENABLED}],
        patcher=scrub_log_record,
    )
    args = parse_args(_argv_for(argv))
    async_handler = ASYNC_COMMANDS.get(args.command)
    if async_handler is not None:
        return asyncio.run(async_handler(args))
    sync_handler = SYNC_COMMANDS.get(args.command)
    if sync_handler is not None:
        return sync_handler(args)
    sys.stderr.write("Unknown command: {0}\n".format(args.command))
    return _UNKNOWN_COMMAND_EXIT_CODE
