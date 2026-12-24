"""Typed descriptor for a single player-visible entity in a scene.

The entity-markup post-match wraps any of the entity's ``names`` in narrator prose as a hit for ``id``.
"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, field_validator

from models.scene import clean_names

VisibleEntityKind = Literal["npc", "poi", "item"]


class VisibleEntity(BaseModel):
    """One addressable entity currently visible to the player."""

    kind: VisibleEntityKind
    id: str
    names: list[str]

    @property
    def primary_name(self) -> str:
        return self.names[0]

    @field_validator("names")
    @classmethod
    def _names_non_empty(cls, raw: list[str]) -> list[str]:
        return clean_names(raw, "VisibleEntity")

    @field_validator("id")
    @classmethod
    def _id_non_empty(cls, raw: str) -> str:
        # An empty id would serialize to `data-id=""` spans and break chip click handlers.
        stripped = raw.strip()
        if not stripped:
            raise ValueError("VisibleEntity.id must be a non-empty string")
        return stripped
