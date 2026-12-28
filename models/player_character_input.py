"""Input DTO for player character creation at game start.

Distinct from :class:`models.game_state.PlayerState` so request bodies cannot set runtime fields
(``location_id``, ``known_npcs``, ``learned_facts``, ...).
"""

from __future__ import annotations

from pydantic import BaseModel

from models.inventory import Item


class PlayerCharacterInput(BaseModel):
    """Player-provided character info; everything is optional, so the player can stay anonymous."""

    name: str = ""
    appearance: str = ""
    inventory: list[str | Item] = []
    origin_era: str = ""
