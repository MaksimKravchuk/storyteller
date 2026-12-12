"""World Reactor response schema: the physical outcome of a player acting on a scene object.

Class docstrings and field descriptions are LLM-facing: they ship in the
strict structured-output JSON Schema, so edit them as prompt text.
"""

from __future__ import annotations

from typing import NamedTuple

from pydantic import BaseModel, Field


class DelayedEventDraft(BaseModel):
    """A delayed physical consequence at the current place, e.g. a fire spreading in a quarter hour."""

    name: str = Field(description="Short name of the consequence.")
    hours_from_now: float = Field(description="Game hours until it happens, e.g. 0.25.")
    on_complete_description: str = Field(default="", description="One factual sentence: what happens then.")


class WorldEffect(BaseModel):
    """Strictly physical outcome of the player's action on one object."""

    narration: str = Field(default="", description="2-3 factual sentences on what physically happens.")
    delta: str = Field(default="", description="One sentence on the lasting state change; empty when none.")
    inventory_add: list[str] = Field(default_factory=list, description="Items the player gains; usually empty.")
    inventory_remove: list[str] = Field(
        default_factory=list,
        description="Player inventory items consumed, destroyed or lost, named as listed; usually empty.",
    )
    delayed_events: list[DelayedEventDraft] = Field(
        default_factory=list,
        description="Delayed physical consequences; usually empty.",
    )


class WorldEffectResult(NamedTuple):
    """Narrations for the Narrator and per-target deltas (aligned with the targets) for the witness broadcast."""

    narrations: list[str]
    deltas: list[str]
