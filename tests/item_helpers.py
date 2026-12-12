"""Shared ItemGenerator-related test helpers."""

from __future__ import annotations

from typing import Any


async def default_item_generator_execute(input_data: Any, context: dict | None = None) -> Any:
    """Stub for ItemGenerator.execute: ``batch`` and ``examine`` both tolerate an empty list."""
    return []
