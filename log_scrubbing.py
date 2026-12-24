"""Scrub secrets from log messages before they hit any sink.

The loguru patcher runs on every record, so each sink (stderr, file, network) receives scrubbed text.
"""

from __future__ import annotations

import os
import re
from collections.abc import Iterable
from typing import TYPE_CHECKING

from loguru import logger

if TYPE_CHECKING:
    from loguru import Record

REDACTED = "***REDACTED***"

# With ``diagnose`` on, loguru prints every frame's local values into the traceback at sink time, after
# the patcher ran: a frame holding ``Config(openai_api_key=...)`` would leak the key. Production handlers
# must keep it off. ``backtrace`` prints no values and is safe.
LOGURU_DIAGNOSE_ENABLED = False

# Specific patterns first: the generic ``sk-...`` rule would drop the ``sk-ant-`` / ``sk-proj-`` provider hint.
_PATTERNS = (
    (re.compile(r"sk-ant-[A-Za-z0-9_\-]{20,}"), f"sk-ant-{REDACTED}"),
    (re.compile(r"sk-proj-[A-Za-z0-9_\-]{20,}"), f"sk-proj-{REDACTED}"),
    (re.compile(r"sk-[A-Za-z0-9_\-]{20,}"), f"sk-{REDACTED}"),
    (re.compile(r"(?i)authorization:\s*bearer\s+\S+"), f"Authorization: Bearer {REDACTED}"),
    (re.compile(r"(?i)bearer\s+[A-Za-z0-9_\-.]{20,}"), f"Bearer {REDACTED}"),
    (re.compile(r"postgres(?:ql)?://[^:\s]+:[^@\s]+@"), f"postgres://{REDACTED}@"),
)

_SECRET_ENV_VARS = (
    "OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "GITHUB_TOKEN",
    "FLY_API_TOKEN",
    "DATABASE_URL",
)

# Shorter literals would redact ordinary words.
_MIN_SECRET_LENGTH = 8


def scrub_secrets(text: str, *, extra_values: Iterable[str] = ()) -> str:
    """Redact API keys, bearer tokens, DB URLs, secret env var values and ``extra_values`` from ``text``."""
    if not text:
        return text
    for pattern, replacement in _PATTERNS:
        text = pattern.sub(replacement, text)
    literals = {*extra_values, *(os.environ.get(name, "") for name in _SECRET_ENV_VARS)}
    # Longest first so a secret that contains another one is replaced whole.
    for secret in sorted(literals, key=len, reverse=True):
        if len(secret) >= _MIN_SECRET_LENGTH:
            text = text.replace(secret, REDACTED)
    return text


def scrub_log_record(record: Record) -> None:
    """Loguru patcher: sanitize ``message`` and string ``extra`` fields in place."""
    record["message"] = scrub_secrets(record["message"])
    for key, extra_value in record["extra"].items():
        if isinstance(extra_value, str):
            record["extra"][key] = scrub_secrets(extra_value)


def install_scrubber() -> None:
    """Install the patcher on the global logger; idempotent, other logger configuration stays."""
    logger.configure(patcher=scrub_log_record)
