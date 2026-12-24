from __future__ import annotations

from typing import Annotated, Any
from uuid import UUID

from pydantic import BaseModel, BeforeValidator, ConfigDict, field_validator

from models.base_model import StorytellerBase


def clean_names(names: list[str], context: str) -> list[str]:
    """Strip whitespace and drop blanks, raising when no usable name remains.

    Shared by :class:`PointOfInterest` and :class:`models.visible_entity.VisibleEntity`.
    """
    cleaned = [name.strip() for name in names if name.strip()]
    if not cleaned:
        raise ValueError(f"{context}.names must contain at least one non-empty name")
    return cleaned


class PointOfInterest(StorytellerBase):
    """A named, addressable feature inside a scene or location.

    ``names`` are player-visible aliases, primary label first: the Narrator may use any of them and
    the entity-markup post-match wraps them all.
    """

    names: list[str]

    @property
    def primary_name(self) -> str:
        return self.names[0]

    @field_validator("names")
    @classmethod
    def _names_non_empty(cls, raw: list[str]) -> list[str]:
        return clean_names(raw, "PointOfInterest")


class SceneNPC(BaseModel):
    """Lightweight NPC descriptor within a scene.

    Not a ``StorytellerBase``: ``uuid`` is that of the ``NPCCard`` generated later, never its own.
    """

    role: str  # Short role from LLM, e.g. "guard", "merchant"
    uuid: UUID | None = None  # Set after NPCCard generation


def coerce_point_of_interest(entry: Any) -> PointOfInterest:
    """Convert a ``PointOfInterest``, its dict form, or a bare string (one alias) to a ``PointOfInterest``."""
    if isinstance(entry, PointOfInterest):
        return entry
    if isinstance(entry, str):
        return PointOfInterest(names=[entry])
    if isinstance(entry, dict):
        return PointOfInterest.model_validate(entry)
    raise TypeError(
        f"points_of_interest entry must be str, dict, or PointOfInterest, got {type(entry)}",
    )


def _coerce_points_of_interest(raw: Any) -> list[PointOfInterest]:
    return [] if raw is None else [coerce_point_of_interest(entry) for entry in raw]


# Older saves and the LLM scene response hold bare strings, so entries are coerced one by one.
PointsOfInterest = Annotated[list[PointOfInterest], BeforeValidator(_coerce_points_of_interest)]


class Scene(StorytellerBase):
    """A snapshot of a specific place at a specific time."""

    model_config = ConfigDict(validate_assignment=True)

    location_id: UUID
    description: str = ""
    npcs_present: list[SceneNPC] = []
    points_of_interest: PointsOfInterest = []
    ambient_description: str = ""
    time_of_day: str = "day"
    narrated_text: str = ""  # Filled by the Narrator
    # Scene Builder's name for a place it has not seen before. Transient: only
    # read when the Director registers the new Location, so it is not persisted.
    place_name: str = ""
