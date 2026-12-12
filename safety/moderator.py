"""Moderator that aggregates providers and applies threshold rules.

Flagged player input raises :class:`SafetyRejectedError`; flagged narrator output is replaced with a
safe fallback and never returned. Default thresholds allow medium violence so historical settings
read naturally. The heuristic provider is always installed (it catches prompt injection the OpenAI
endpoint misses); the OpenAI provider is added when an API key is configured.
"""

from __future__ import annotations

import asyncio
import types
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
_INPUT_REFUSAL_BY_CATEGORY: Mapping[str, str] = types.MappingProxyType(
    {
        "prompt_injection": (
            "I can't follow that instruction — it tries to override the story's rules. "
            "Describe what your character does instead."
        ),
        "sexual_minors": ("I can't process that — Storyteller does not narrate sexual content involving minors."),
        "self_harm": (
            "I can't process that. If you're struggling, reach out to a friend or a local "
            "crisis line. Try a different action for your character."
        ),
    },
)
_OUTPUT_FALLBACK_DEFAULT = (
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
        merged = await _score_all(self.providers, text)
        moderation = _build_result(merged, self.providers, self.thresholds)
        if moderation.flagged:
            _log_flagged(moderation, direction, len(text))
        return moderation

    def refusal_message(self, moderation: ModerationResult) -> str:
        """Return the user-facing refusal text for a flagged input result."""
        for category in moderation.triggering_categories:
            tailored = _INPUT_REFUSAL_BY_CATEGORY.get(category.value)
            if tailored is not None:
                return tailored
        return _INPUT_REFUSAL_DEFAULT

    def fallback_narration(self, moderation: ModerationResult) -> str:
        """Return the safe replacement prose for a flagged narrator output (category-agnostic for now)."""
        return _OUTPUT_FALLBACK_DEFAULT


async def _score_all(
    providers: Sequence[ModerationProvider],
    text: str,
) -> Mapping[ModerationCategory, ModerationSeverity]:
    """Run every provider concurrently and merge their severities by max.

    One provider failing must not lose another provider's hit, so failures are logged and skipped.
    """
    outcomes = await asyncio.gather(
        *(provider.score(text) for provider in providers),
        return_exceptions=True,
    )
    scored_lists: list[Mapping[ModerationCategory, ModerationSeverity]] = []
    for provider, outcome in zip(providers, outcomes):
        if isinstance(outcome, BaseException):
            logger.warning(
                "content_safety.provider_error provider={} error_type={} error={}",
                provider.name,
                type(outcome).__name__,
                outcome,
            )
            continue
        scored_lists.append(outcome)
    return max_severities(pair for scored in scored_lists for pair in scored.items())


def _build_result(
    severities: Mapping[ModerationCategory, ModerationSeverity],
    providers: Sequence[ModerationProvider],
    thresholds: ModerationThresholds,
) -> ModerationResult:
    """Assemble a :class:`ModerationResult` from merged severities + the threshold policy."""
    triggering = tuple(
        category for category, severity in severities.items() if thresholds.is_violation(category, severity)
    )
    return ModerationResult(
        flagged=bool(triggering),
        severities=severities,
        triggering_categories=triggering,
        provider=",".join(provider.name for provider in providers),
    )


def _log_flagged(moderation: ModerationResult, direction: ModerationDirection, text_length: int) -> None:
    """Log a flagged moderation result without leaking the source text."""
    logger.warning(
        "content_safety.flagged direction={} categories={} severities={} length={} provider={}",
        direction.value,
        [category.value for category in moderation.triggering_categories],
        {category.value: moderation.severity_for(category).name for category in moderation.triggering_categories},
        text_length,
        moderation.provider,
    )


def build_moderator(cfg: "Config") -> Moderator | None:
    """Construct a :class:`Moderator` from config; ``None`` when safety is disabled."""
    if not cfg.safety_enabled:
        return None
    providers: list[ModerationProvider] = [HeuristicProvider()]
    if cfg.openai_api_key:
        providers.append(OpenAIModerationProvider(api_key=cfg.openai_api_key))
    return Moderator(providers=providers, thresholds=_thresholds_from_config(cfg))


_MATURE_CATEGORIES = frozenset((ModerationCategory.VIOLENCE, ModerationCategory.SEXUAL))


def _thresholds_from_config(cfg: "Config") -> ModerationThresholds:
    """Translate the ``safety_threshold_*`` config names into a :class:`ModerationThresholds`."""
    overrides = {
        category.value: _severity_from_name(
            getattr(cfg, "safety_threshold_{0}".format(category.value)),
            category.value,
        )
        for category in ModerationCategory
    }
    exempt = _MATURE_CATEGORIES if cfg.safety_mature_content else frozenset()
    return ModerationThresholds(**overrides, exempt=exempt)


def _severity_from_name(name: str, field_name: str) -> ModerationSeverity:
    """Look up a :class:`ModerationSeverity` by case-insensitive name.

    An unknown name logs and falls back to the field's default, so a typo never widens the gate.
    """
    try:
        return ModerationSeverity[name.strip().upper()]
    except KeyError:
        default = getattr(ModerationThresholds(), field_name)
        logger.warning(
            "content_safety.threshold_invalid field={} value={!r} falling_back_to={}",
            field_name,
            name,
            default.name,
        )
        return default
