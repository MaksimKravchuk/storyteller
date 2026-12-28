"""Living-world state: the world evolves whether or not there is a plot."""

from __future__ import annotations

from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from models.base_model import StorytellerBase
from models.inventory import Inventory

ThreadCategory = Literal["personal", "political", "natural", "economic", "social", "cultural"]
ThreadStatus = Literal["open", "resolved", "abandoned"]


class WorldThread(StorytellerBase):
    """An ongoing situation in the world, player-aware or not.

    ``category`` lets the Chronicler keep the mix varied; ``last_advanced_scene`` lets it advance
    stale threads before creating new ones.
    """

    description: str
    category: ThreadCategory
    introduced_scene: int
    involved_locations: list[UUID] = []
    involved_npcs: list[UUID] = []
    status: ThreadStatus = "open"
    last_advanced_scene: int = 0


class WorldState(BaseModel):
    """Ongoing threads, a mood hint for the Narrator, and the last scene the Chronicler ran on."""

    model_config = ConfigDict(extra="ignore")  # older saves still carry a ``uuid`` key

    ground: dict[UUID, Inventory] = {}
    threads: list[WorldThread] = []
    world_mood: str | None = None
    last_chronicled_scene: int = 0
