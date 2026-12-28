from __future__ import annotations

from typing import Any
from uuid import UUID

from pydantic import ConfigDict, Field

from knowledge.graph import KnowledgeGraph
from models.base_model import StorytellerBase
from models.inventory import Inventory
from models.location import Location
from models.npc_card import NPCCard
from models.scene import Scene
from models.scene_action_log import SceneActionEntry
from models.setting import Setting
from models.visible_entity import VisibleEntity
from models.world_state import WorldState

INITIAL_GAME_CLOCK: float = 0.0


def _time_of_day_label(hour_of_day: float) -> str:
    if hour_of_day < 6:
        return "night"
    if hour_of_day < 12:
        return "morning"
    if hour_of_day < 18:
        return "afternoon"
    return "evening"


class PlayerState(StorytellerBase):
    """Mutable state for the player character.

    ``known_npcs`` are the NPCs the player has been introduced to; it gates names vs. descriptors.
    ``player_event_log`` is a capped log of notable turn outcomes for the Character sidebar.
    ``learned_facts`` are the KnowledgeNodes the player has witnessed or been told.
    """

    name: str = "Player"
    location_id: UUID | None = None
    inventory: Inventory = []
    appearance: str = ""
    origin_era: str = ""
    physical_status: str = "healthy"
    known_npcs: set[UUID] = Field(default_factory=set)
    player_event_log: list[str] = []
    learned_facts: set[UUID] = Field(default_factory=set)


class GameState(StorytellerBase):
    """Central mutable state for an active game session, shared by reference with every agent."""

    model_config = ConfigDict(arbitrary_types_allowed=True)  # KnowledgeGraph has no pydantic schema

    setting: Setting
    knowledge_graph: KnowledgeGraph
    player: PlayerState = Field(default_factory=PlayerState)
    current_scene: Scene | None = None
    locations: dict[UUID, Location] = {}
    npcs: dict[UUID, NPCCard] = {}
    turn_count: int = 0
    round_number: int = 0
    scene_number: int = 0
    game_clock: float = INITIAL_GAME_CLOCK
    game_time: str = "morning"
    conversation_log: list[dict[str, Any]] = []
    scene_conversation_log: list[dict[str, Any]] = []
    scene_action_log: list[SceneActionEntry] = []
    pending_clarification: list[dict[str, Any]] | None = None
    world_state: WorldState = Field(default_factory=WorldState)
    last_visible_entities: list[VisibleEntity] = []

    def advance_clock(self, hours: float) -> None:
        """Advance the game clock and update the time-of-day label."""
        self.game_clock += hours
        self.game_time = _time_of_day_label(self.game_clock % 24)
