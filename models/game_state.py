from __future__ import annotations

from typing import Any
from uuid import UUID

from pydantic import ConfigDict, Field

from knowledge.graph import KnowledgeGraph
from models.base_model import StorytellerBase
from models.location import Location
from models.npc_card import NPCCard
from models.scene import Scene
from models.scene_action_log import SceneActionEntry
from models.setting import Setting
from models.visible_entity import VisibleEntity
from models.world_state import WorldState

INITIAL_GAME_CLOCK: float = float(0)


_DAWN_HOUR = 6
_NOON_HOUR = 12
_EVENING_HOUR = 18


def _time_of_day_label(hour_of_day: float) -> str:
    if hour_of_day < _DAWN_HOUR:
        return "night"
    if hour_of_day < _NOON_HOUR:
        return "morning"
    if hour_of_day < _EVENING_HOUR:
        return "afternoon"
    return "evening"


class PlayerState(StorytellerBase):
    """Mutable state for the player character.

    ``known_npcs`` carries the UUIDs of NPCs the player has been procedurally
    introduced to; the Narrator uses it to gate names vs. descriptors.
    ``player_event_log`` is a capped running log of notable turn outcomes
    (new NPC, completed event, object interaction) surfaced in the Character
    sidebar. ``learned_facts`` holds UUIDs of KnowledgeNodes the player has
    personally witnessed or been told.
    """

    name: str = "Player"
    location_id: UUID | None = None
    inventory: list[str] = []
    appearance: str = ""
    origin_era: str = ""
    physical_status: str = "healthy"
    known_npcs: set[UUID] = Field(default_factory=set)
    player_event_log: list[str] = []
    learned_facts: set[UUID] = Field(default_factory=set)


class GameState(StorytellerBase):
    """Central mutable state for an active game session.

    Every agent receives a reference to the same ``GameState`` so they
    can read (and, where appropriate, update) the world.
    ``arbitrary_types_allowed`` is required because :class:`KnowledgeGraph`
    is a NetworkX-backed object with no pydantic schema.
    """

    model_config = ConfigDict(arbitrary_types_allowed=True)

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
        _store_clock(self, self.game_clock + hours)


def _store_clock(state: GameState, new_clock: float) -> None:
    """Write the new clock and derived time-of-day label onto ``state``.

    Lives outside the class so the ``self.game_clock`` / ``self.game_time``
    assignments do not shadow the pydantic class-level defaults (WPS601).
    """
    state.game_clock = new_clock
    state.game_time = _time_of_day_label(new_clock % 24)
