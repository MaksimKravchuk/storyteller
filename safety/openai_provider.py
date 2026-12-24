"""Moderation provider backed by OpenAI's ``omni-moderation-latest`` endpoint."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any

from loguru import logger

from safety.result import ModerationCategory, ModerationSeverity, max_severities

if TYPE_CHECKING:
    from openai import AsyncOpenAI
    from openai.types import ModerationCreateResponse

# Moderation runs on every action and narration; it must not stall a turn.
_REQUEST_TIMEOUT_S = 15

# ``score >= bucket``; anything below LOW is ``NONE``.
_SCORE_BUCKETS = (
    (0.8, ModerationSeverity.HIGH),
    (0.5, ModerationSeverity.MEDIUM),
    (0.2, ModerationSeverity.LOW),
)

# Unknown wire categories are ignored until they get an entry here.
_OPENAI_CATEGORY_MAP = {
    # Plain "violence" (a scuffle, a sword blow) is the stuff of the story; only gore is gated.
    "violence/graphic": ModerationCategory.VIOLENCE,
    "sexual": ModerationCategory.SEXUAL,
    "sexual/minors": ModerationCategory.SEXUAL_MINORS,
    "harassment": ModerationCategory.HARASSMENT,
    "harassment/threatening": ModerationCategory.HARASSMENT,
    "hate": ModerationCategory.HATE,
    "hate/threatening": ModerationCategory.HATE,
    "self-harm": ModerationCategory.SELF_HARM,
    "self-harm/intent": ModerationCategory.SELF_HARM,
    "self-harm/instructions": ModerationCategory.SELF_HARM,
    "illicit": ModerationCategory.ILLICIT,
    "illicit/violent": ModerationCategory.ILLICIT,
}


class ModerationProviderError(RuntimeError):
    """Raised when an upstream moderation provider call fails."""


@dataclass
class OpenAIModerationProvider:
    """Provider backed by OpenAI's moderation endpoint; API errors raise :class:`ModerationProviderError`."""

    api_key: str | None = None
    model: str = "omni-moderation-latest"
    name: str = "openai"
    _client: Any = field(default=None, init=False, repr=False)

    async def score(self, text: str) -> Mapping[ModerationCategory, ModerationSeverity]:
        if not text.strip():
            return {}
        from openai import APIError  # connection, timeout, status and rate-limit errors all subclass it

        client = self._get_client()
        try:
            response = await client.moderations.create(model=self.model, input=text)
        except APIError as exc:
            logger.warning("content_safety.openai_error type={} message={}", type(exc).__name__, exc)
            # Generic message so URLs / payloads in ``str(exc)`` never reach a 500 detail.
            raise ModerationProviderError("openai moderation request failed") from exc
        return severities_from_response(response)

    def _get_client(self) -> AsyncOpenAI:
        if self._client is None:
            from openai import AsyncOpenAI

            self._client = AsyncOpenAI(api_key=self.api_key, timeout=_REQUEST_TIMEOUT_S)
        return self._client


def score_to_severity(score: float) -> ModerationSeverity:
    """Map a 0–1 score from the OpenAI moderation endpoint to a severity bucket."""
    for bucket_threshold, bucket_severity in _SCORE_BUCKETS:
        if score >= bucket_threshold:
            return bucket_severity
    return ModerationSeverity.NONE


def severities_from_response(response: ModerationCreateResponse) -> Mapping[ModerationCategory, ModerationSeverity]:
    """Bucket the scores of an OpenAI moderation response by our categories."""
    if not response.results:
        return {}
    # The SDK's Python field names are ``sexual_minors``; the map keys are the wire names.
    scores = response.results[0].category_scores.model_dump(by_alias=True)
    return max_severities(
        (_OPENAI_CATEGORY_MAP[wire_key], score_to_severity(float(raw_score)))
        for wire_key, raw_score in scores.items()
        if wire_key in _OPENAI_CATEGORY_MAP
    )
