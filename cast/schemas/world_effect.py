"""World Reactor response schema: the physical outcome of a player acting on a scene object.

Class docstrings and field descriptions are LLM-facing: they ship in the
strict structured-output JSON Schema, so edit them as prompt text.
"""

from __future__ import annotations

from pydantic import BaseModel, Field

from models.inventory import Item, Money, Placement


class DelayedEventDraft(BaseModel):
    """A delayed physical consequence at the current place, e.g. a fire spreading in a quarter hour."""

    name: str = Field(description="Short name of the consequence.")
    hours_from_now: float = Field(description="Game hours until it happens, e.g. 0.25.")
    on_complete_description: str = Field(default="", description="One factual sentence: what happens then.")


class ItemChange(BaseModel):
    """Update an existing item by the UUID shown in the scene inventory."""

    item_id: str
    destination: str = Field(
        default="", description="player, ground, open container UUID or present NPC UUID. Empty to keep in place."
    )
    placement: Placement | None = None
    opened: bool | None = Field(default=None, description="Open or close an unlocked container, null to leave alone.")


class WorldEffect(BaseModel):
    """Strictly physical outcome of the player's action on one object."""

    narration: str = Field(default="", description="2-3 factual sentences on what physically happens.")
    delta: str = Field(default="", description="One sentence on the lasting state change; empty when none.")
    item_changes: list[ItemChange] = Field(default_factory=list)
    inventory_add: list[Item] = Field(default_factory=list, description="Items the player gains; usually empty.")
    inventory_remove: list[str | Money] = Field(
        default_factory=list,
        description="Copy the exact entry UUID for a lost object. For money supply currency and amount spent.",
    )
    delayed_events: list[DelayedEventDraft] = Field(
        default_factory=list,
        description="Delayed physical consequences; usually empty.",
    )
