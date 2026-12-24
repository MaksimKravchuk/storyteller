from __future__ import annotations

import logging
from enum import StrEnum

from pydantic import Field, field_validator

from models.base_model import StorytellerBase

_log = logging.getLogger(__name__)


class RelationshipKind(StrEnum):
    ALLY = "ally"
    FRIEND = "friend"
    NEUTRAL = "neutral"
    RIVAL = "rival"
    ENEMY = "enemy"
    KIN = "kin"
    SUBORDINATE = "subordinate"
    SUPERIOR = "superior"


class Relationship(StorytellerBase):
    """A directed relationship from one character to another.

    ``intensity`` is negative for hostile, positive for warm. ``note`` is narrative colour, never parsed.
    """

    target_uuid: str
    kind: RelationshipKind
    intensity: int = Field(default=0, ge=-3, le=3)
    note: str = ""
    established_turn: int | None = None
    source_thread_uuid: str | None = None

    @field_validator("kind", mode="before")
    @classmethod
    def coerce_kind(cls, raw_kind: object) -> object:
        if not isinstance(raw_kind, str):
            return raw_kind
        try:
            return RelationshipKind(raw_kind.strip().lower())
        except ValueError:
            _log.warning("Unknown relationship kind %r, defaulting to neutral", raw_kind)
            return RelationshipKind.NEUTRAL
