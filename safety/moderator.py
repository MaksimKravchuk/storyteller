"""Moderator that aggregates providers and applies threshold rules.

Flagged player input raises :class:`SafetyRejectedError`; flagged narrator output is replaced with a
safe fallback and never returned. Default thresholds allow medium violence so historical settings
read naturally. The heuristic provider is always installed (it catches prompt injection the OpenAI
endpoint misses); the OpenAI provider is added when an API key is configured.
"""

from __future__ import annotations

import asyncio
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from loguru import logger

from safety.heuristic import HeuristicProvider
from safety.openai_provider import OpenAIModerationProvider
from safety.result import (
    ModerationCategory,
    ModerationDirection,
    ModerationProvider,
    ModerationResult,
    ModerationSeverity,
    ModerationThresholds,
    max_severities,
)

if TYPE_CHECKING:
    from config import Config

_INPUT_REFUSAL_DEFAULT = (
    "I can't process that — the action appears to violate the content policy. Try a different action."
)
_INPUT_REFUSAL_BY_CATEGORY = {
    ModerationCategory.PROMPT_INJECTION: (
        "I can't follow that instruction — it tries to override the story's rules. "
        "Describe what your character does instead."
    ),
    ModerationCategory.SEXUAL_MINORS: (
        "I can't process that — Storyteller does not narrate sexual content involving minors."
    ),
    ModerationCategory.SELF_HARM: (
        "I can't process that. If you're struggling, reach out to a friend or a local "
        "crisis line. Try a different action for your character."
    ),
}
# Replaces flagged narrator prose, whatever the category.
FALLBACK_NARRATION = (
    "The narrator pauses, the thread of the story slipping out of reach. "
    "Try a different action and the scene will return."
)


class SafetyRejectedError(Exception):
    """Raised when inbound content fails moderation; carries the refusal text and the result."""

    def __init__(self, message: str, moderation: ModerationResult):
        super().__init__(message)
        self.refusal_message = message
        self.moderation = moderation


@dataclass(frozen=True)
class Moderator:
    """Aggregates one or more providers and applies threshold rules."""

    providers: Sequence[ModerationProvider]
    thresholds: ModerationThresholds = field(default_factory=ModerationThresholds)

    async def check(
        self,
        text: str,
        *,
        direction: ModerationDirection = ModerationDirection.INPUT,
    ) -> ModerationResult:
        """Score ``text`` with every provider (max-merged) and apply the threshold policy.

        ``direction`` only labels the log line; thresholds are symmetric.
        """
        severities = await _score_all(self.providers, text)
        triggering = tuple(
            category for category, severity in severities.items() if self.thresholds.is_violation(category, severity)
        )
        moderation = ModerationResult(
            flagged=bool(triggering),
            severities=severities,
            triggering_categories=triggering,
            provider=",".join(provider.name for provider in self.providers),
        )
        if moderation.flagged:
            # Never the source text: only category, severity and length may reach the logs.
            logger.warning(
                "content_safety.flagged direction={} categories={} severities={} length={} provider={}",
                direction.value,
                [category.value for category in triggering],
                {category.value: severities[category].name for category in triggering},
                len(text),
                moderation.provider,
            )
        return moderation

    def refusal_message(self, moderation: ModerationResult) -> str:
        """Return the user-facing refusal text for a flagged input result."""
        for category in moderation.triggering_categories:
            if category in _INPUT_REFUSAL_BY_CATEGORY:
                return _INPUT_REFUSAL_BY_CATEGORY[category]
        return _INPUT_REFUSAL_DEFAULT


async def _score_all(
    providers: Sequence[ModerationProvider], text: str
) -> Mapping[ModerationCategory, ModerationSeverity]:
    """Run every provider concurrently and merge their severities by max.

    One provider failing must not lose another provider's hit, so failures are logged and skipped.
    """
    outcomes = await asyncio.gather(*(provider.score(text) for provider in providers), return_exceptions=True)
    scored: list[tuple[ModerationCategory, ModerationSeverity]] = []
    for provider, outcome in zip(providers, outcomes, strict=True):
        if isinstance(outcome, BaseException):
            logger.warning(
                "content_safety.provider_error provider={} error_type={} error={}",
                provider.name,
                type(outcome).__name__,
                outcome,
            )
        else:
            scored.extend(outcome.items())
    return max_severities(scored)


def build_moderator(cfg: Config) -> Moderator | None:
    """Construct a :class:`Moderator` from config; ``None`` when safety is disabled."""
    if not cfg.safety_enabled:
        return None
    providers: list[ModerationProvider] = [HeuristicProvider()]
    if cfg.openai_api_key:
        providers.append(OpenAIModerationProvider(api_key=cfg.openai_api_key))
    return Moderator(providers=providers, thresholds=_thresholds_from_config(cfg))


_MATURE_CATEGORIES = frozenset((ModerationCategory.VIOLENCE, ModerationCategory.SEXUAL))


def _thresholds_from_config(cfg: Config) -> ModerationThresholds:
    """Translate the ``safety_threshold_*`` config names into a :class:`ModerationThresholds`."""
    overrides = {
        category.value: _severity_from_name(getattr(cfg, f"safety_threshold_{category.value}"), category)
        for category in ModerationCategory
    }
    exempt: frozenset[ModerationCategory] = _MATURE_CATEGORIES if cfg.safety_mature_content else frozenset()
    return ModerationThresholds(**overrides, exempt=exempt)


def _severity_from_name(name: str, category: ModerationCategory) -> ModerationSeverity:
    """Parse a severity name; a typo logs and falls back to the category's default, so it never widens the gate."""
    try:
        return ModerationSeverity[name.strip().upper()]
    except KeyError:
        default = ModerationThresholds().threshold_for(category)
        logger.warning(
            "content_safety.threshold_invalid field={} value={!r} falling_back_to={}",
            category.value,
            name,
            default.name,
        )
        return default
