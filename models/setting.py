from __future__ import annotations

from pydantic import Field

from models.base_model import StorytellerBase


class Setting(StorytellerBase):
    """Structured historical / geographical context produced by the Data Miner."""

    name: str
    time_period: str
    region: str
    summary: str
    key_persons: list[dict[str, str]] = []
    key_events: list[dict[str, str]] = []
    locations: list[dict[str, str]] = []
    traditions: list[str] = []
    technologies: list[str] = []
    social_structure: str = ""

    # Transient setup hints. Only the resulting player inventory and game clock persist.
    opening_hour: int | None = Field(default=None, exclude=True)
    opening_inventory: list[str] = Field(default_factory=list, exclude=True)
