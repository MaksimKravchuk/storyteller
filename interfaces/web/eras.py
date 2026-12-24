"""Choose optional stage artwork from the researched setting, independently of the scene."""

from __future__ import annotations

import re
from typing import Literal

from models.setting import Setting

Backdrop = Literal["rome", "moscow"]

_ROME = re.compile(r"\b(?:rome|рим[аеу]?|римом)\b")
_MOSCOW = re.compile(r"\b(?:moscow|москв[аыеу]|москвой)\b")
_EARLY_TWENTIETH = re.compile(
    r"\b(?:начал[оае]\s+(?:[xх]{2}|20(?:-?го)?)\s*(?:века?|в)"
    r"|early[ -](?:20th|twentieth)[ -]century|early 1900s)\b",
)
_ANCIENT = re.compile(
    r"\b(?:ancient rome|древн(?:ий|его|ем) рим[ае]?|roman republic|римская республика|античность"
    r"|[1-5](?:st|nd|rd|th) century|(?:i{1,3}|iv|v|[1-5])\s*(?:век[ае]?|в))\b",
)
_BEFORE_COMMON_ERA = re.compile(r"\b(?:до\s*н\.?\s*э|b\.?c\.?e?)\b")
_LAST_ROMAN_YEAR = 476
_ROME_FOUNDING_BCE = 753
_MOSCOW_START = 1900
_MOSCOW_END = 1917


def _early_moscow(period: str) -> bool:
    if _BEFORE_COMMON_ERA.search(period):
        return False
    years = re.findall(r"\b(\d{4})s?\b", period)
    if years:
        return all(_MOSCOW_START <= int(year) <= _MOSCOW_END for year in years)
    return bool(_EARLY_TWENTIETH.search(period))


def _ancient_rome(period: str) -> bool:
    years = re.findall(r"\b\d+\b(?!\s*(?:-?(?:й|го)\s*)?в(?:ек[ае]?)?\b)", period)
    if not years:
        return bool(_ANCIENT.search(period))
    limit = _ROME_FOUNDING_BCE if _BEFORE_COMMON_ERA.search(period) else _LAST_ROMAN_YEAR
    if any(len(year) > 3 for year in years):
        return False
    return all(0 < int(year) <= limit for year in years)


def stage_backdrop(setting: Setting) -> Backdrop | None:
    """Prefer a neutral stage when the place or period is outside the illustrated catalogue."""
    place = f"{setting.name} {setting.region}".casefold()
    period = (setting.time_period.strip() or setting.name).casefold()
    rome = _ROME.search(place)
    moscow = _MOSCOW.search(place)
    if rome and moscow:
        return None
    if moscow and _early_moscow(period):
        return "moscow"
    if rome and _ancient_rome(period):
        return "rome"
    return None
