"""Shared result types for the content-safety pipeline.

These types are consumed by every provider and by the moderator itself.
Keeping them in a leaf module avoids the import cycle that would
otherwise form between :mod:`safety.moderator` and the providers in
:mod:`safety.heuristic` / :mod:`safety.openai_provider`.

:class:`ModerationThresholds` lives here too: its dataclass field names mirror
:class:`ModerationCategory` values exactly (``violence`` / ``sexual_minors`` /
etc.), so threshold lookup goes through ``getattr(self, category.value)`` and a
new category never needs more than one map entry to wire up. Operators override
defaults via the ``safety_threshold_*`` fields on :class:`config.Config`.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
import functools
from dataclasses import dataclass, field
from enum import Enum
from typing import Protocol


@functools.total_ordering
class ModerationSeverity(Enum):
    """Coarse severity buckets that each provider must map its scores to.

    Ordering is meaningful: ``HIGH > MEDIUM > LOW > NONE``. ``total_ordering``
    derives the remaining operators from ``__lt__`` so that
    ``severity >= threshold`` works.
    """

    NONE = 0
    LOW = 1
    MEDIUM = 2
    HIGH = 3

    def __lt__(self, other: object) -> bool:
        if not isinstance(other, ModerationSeverity):
            return NotImplemented
        return self.value < other.value


class ModerationCategory(Enum):
    """Categories the moderator can flag.

    ``PROMPT_INJECTION`` is carried by the heuristic provider — the OpenAI
    moderation endpoint does not surface a comparable signal.
    """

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

    ``severities`` is a category→severity map covering every category that
    was scored (categories not present default to ``NONE`` on lookup).
    ``triggering_categories`` lists the categories whose severity met or
    exceeded the configured threshold; ``flagged`` MUST equal
    ``bool(triggering_categories)`` — :meth:`__post_init__` enforces it so
    callers can't construct an invalid combined state.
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
    """Per-category severity thresholds.

    Defaults are tuned for historical text-quest narration: medium-severity
    violence (sword fights, sieges) passes, but explicit sexual content,
    minors, self-harm instructions, and prompt-injection attempts are gated.
    """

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
        """Return a category→severity map for ``text``.

        Categories the provider does not score should be omitted (callers
        treat absent entries as :attr:`ModerationSeverity.NONE`).
        """
        ...
