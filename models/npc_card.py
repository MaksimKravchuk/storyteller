from __future__ import annotations

from typing import TYPE_CHECKING

from pydantic import Field

from models.character import Character
from models.goal import Goal
from models.values_vector import ValuesVector

if TYPE_CHECKING:
    from models.game_state import GameState


class NPCCard(Character):
    """Character profile created by the NPC Generator plus its runtime state."""

    conversation_history: list[dict[str, str]] = []
    current_mood: str = "neutral"
    physical_status: str = "healthy"
    hostility_level: int = 0
    recent_hostile_actions: list[dict[str, str]] = []
    values_vector: ValuesVector = Field(default_factory=ValuesVector)
    life_goal: Goal | None = None
    tactical_goal: Goal | None = None
    # Transient per-turn lower bound on ``current_mood``, set by ``cast.npc.emotional_memory`` so an
    # LLM-emitted calm cannot erase a derived hostile mood before the retaliation mechanic reads it.
    # Re-derived every turn, so it is not persisted.
    emotional_mood_floor: str | None = None

    def label_for_player(self, game_state: GameState, role_fallback: str) -> str:
        """Return the primary label the player should see for this NPC."""
        return self.known_names_for_player(game_state, role_fallback)[0]

    def known_names_for_player(self, game_state: GameState, role_fallback: str) -> list[str]:
        """Return every alias the player may read for this NPC this turn, primary label first.

        Introduced NPCs (``uuid`` in ``player.known_npcs``) go by name and occupation; strangers only
        by ``short_descriptor``, else ``role_fallback``, so their name never leaks.
        """
        if self.uuid in game_state.player.known_npcs:
            aliases = [self.name]
            if self.occupation:
                aliases = [f"{self.name} ({self.occupation})", self.name, f"the {self.occupation}"]
            return list(dict.fromkeys(alias.strip() for alias in aliases if alias.strip()))
        return [self.short_descriptor.strip() or role_fallback]
