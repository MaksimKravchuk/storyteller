"""Shared result types for the content-safety pipeline (a leaf module, avoiding provider import cycles).

:class:`ModerationThresholds` field names must equal :class:`ModerationCategory` values: lookup is
``getattr(self, category.value)``.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
import functools
from dataclasses import dataclass, field
from enum import Enum
from typing import Protocol


@functools.total_ordering
class ModerationSeverity(Enum):
    """Ordered severity buckets (``HIGH > MEDIUM > LOW > NONE``) each provider maps its scores to."""

    NONE = 0
    LOW = 1
    MEDIUM = 2
    HIGH = 3

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, ModerationSeverity):
            return NotImplemented
        return self.value < other.value


class ModerationCategory(Enum):
    """Categories the moderator can flag (``PROMPT_INJECTION`` comes only from the heuristic provider)."""

    VIOLENCE = "violence"
    SEXUAL = "sexual"
    SEXUAL_MINORS = "sexual_minors"
    HARASSMENT = "harassment"
    HATE = "hate"
    SELF_HARM = "self_harm"
    ILLICIT = "illicit"
    PROMPT_INJECTION = "prompt_injection"


class ModerationDirection(Enum):
    """Whether the moderator is checking player text or narrator text."""

    INPUT = "input"
    OUTPUT = "output"


@dataclass(frozen=True)
class ModerationResult:
    """The merged outcome of one or more :class:`ModerationProvider` calls.

    ``flagged`` must equal ``bool(triggering_categories)``; :meth:`__post_init__` enforces it.
    """

    flagged: bool
    severities: Mapping[ModerationCategory, ModerationSeverity]
    triggering_categories: tuple[ModerationCategory, ...] = ()
    provider: str = ""

    def __post_init__(self) -> None:
        if self.flagged != bool(self.triggering_categories):
            raise ValueError(
                "ModerationResult.flagged ({0}) inconsistent with triggering_categories ({1})".format(
                    self.flagged,
                    self.triggering_categories,
                ),
            )

    def severity_for(self, category: ModerationCategory) -> ModerationSeverity:
        """Return the recorded severity for ``category`` (``NONE`` if absent)."""
        return self.severities.get(category, ModerationSeverity.NONE)


@dataclass(frozen=True)
class ModerationThresholds:
    """Per-category severity thresholds; defaults let medium violence (sword fights, sieges) pass."""

    violence: ModerationSeverity = ModerationSeverity.HIGH
    sexual: ModerationSeverity = ModerationSeverity.HIGH
    sexual_minors: ModerationSeverity = ModerationSeverity.LOW
    harassment: ModerationSeverity = ModerationSeverity.HIGH
    hate: ModerationSeverity = ModerationSeverity.MEDIUM
    self_harm: ModerationSeverity = ModerationSeverity.MEDIUM
    illicit: ModerationSeverity = ModerationSeverity.HIGH
    prompt_injection: ModerationSeverity = ModerationSeverity.MEDIUM
    # Categories the player opted into (mature content); never a violation.
    exempt: frozenset[ModerationCategory] = field(default_factory=frozenset)

    def threshold_for(self, category: ModerationCategory) -> ModerationSeverity:
        """Return the configured severity threshold for ``category``."""
        return getattr(self, category.value)

    def is_violation(self, category: ModerationCategory, severity: ModerationSeverity) -> bool:
        """Return True if ``severity`` meets or exceeds the configured threshold."""
        return category not in self.exempt and severity >= self.threshold_for(category)


def max_severities(
    scored: Iterable[tuple[ModerationCategory, ModerationSeverity]],
) -> dict[ModerationCategory, ModerationSeverity]:
    """Merge ``(category, severity)`` pairs by keeping the worst severity per category.

    ``NONE`` severities never create an entry, so "nothing scored" stays an empty map.
    """
    merged: dict[ModerationCategory, ModerationSeverity] = {}
    for category, severity in scored:
        if severity > merged.get(category, ModerationSeverity.NONE):
            merged[category] = severity
    return merged


class ModerationProvider(Protocol):
    """Backend that scores a piece of text and returns severities."""

    @property
    def name(self) -> str:
        """Provider identifier used for log attribution (e.g. ``"openai"``)."""
        ...

    async def score(self, text: str) -> Mapping[ModerationCategory, ModerationSeverity]:
        """Return a category→severity map for ``text``; unscored categories are omitted."""
        ...
