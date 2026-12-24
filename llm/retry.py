"""One bounded-backoff retry loop shared by the OpenAI and Anthropic clients.

Both SDKs run with ``max_retries=0`` so retries live here only, are counted in
the reliability metrics, and never multiply with SDK-internal retries.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from typing import TypeVar

from loguru import logger

_ReplyT = TypeVar("_ReplyT")

_MAX_ATTEMPTS = 3
_BASE_DELAY = 2.0
# Same ceiling the SDKs applied to server-directed ``Retry-After`` delays.
_MAX_SERVER_DELAY_S = 60.0


def server_delay(exc: Exception) -> float:
    """Return the response's ``retry-after-ms`` / ``retry-after`` seconds, capped; 0 when absent or unparsable."""
    response = getattr(exc, "response", None)
    if response is None:
        return 0
    retry_after_ms = response.headers.get("retry-after-ms")
    try:
        if retry_after_ms is None:
            seconds = float(response.headers.get("retry-after", 0))
        else:
            seconds = float(retry_after_ms) / 1000
    except ValueError:  # HTTP-date form: fall back to our own backoff
        return 0
    return min(max(seconds, 0), _MAX_SERVER_DELAY_S)


async def call_with_retry(
    create: Callable[[], Awaitable[_ReplyT]],
    retry_on: tuple[type[Exception], ...],
    agent: str,
) -> _ReplyT:
    """Invoke ``create`` with bounded exponential backoff on the ``retry_on`` exceptions.

    Backoff is 2 s, 4 s, ... or the server's longer ``Retry-After``; other errors propagate.
    """
    from cast import _reliability_metrics

    for attempt in range(1, _MAX_ATTEMPTS):
        try:
            return await create()
        except retry_on as exc:
            delay = max(_BASE_DELAY * 2 ** (attempt - 1), server_delay(exc))
            _reliability_metrics.record_retry(agent, attempt)
            logger.warning(
                "{} transient error (attempt {}/{}); retrying in {}s: {}", agent, attempt, _MAX_ATTEMPTS, delay, exc
            )
            await asyncio.sleep(delay)
    return await create()
