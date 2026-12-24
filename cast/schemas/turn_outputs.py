"""Typed contract for what one Director turn produced: the Narrator's and World Chronicler's input.

Every field is optional, so a pure wait, a scene rebuild or a dialogue-only turn leaves the rest empty.
"""

from __future__ import annotations

from pydantic import UUID4, BaseModel, ConfigDict, Field

from cast.schemas.witness import WitnessedAggression
from models.scene import Scene
from models.world_state import WorldThread


class DialogueEntry(BaseModel):
    """One NPC's reply to the player's action.

    ``npc_uuid`` gates the player-facing label on ``player.known_npcs``, so an unmet NPC's name never
    reaches the prose; ``npc_name`` is the real name, for internal consumers only. Production always
    sets the uuid; without one the label falls back to ``npc_name``. ``contest_roll`` is the dice summary.
    """

    npc_uuid: UUID4 | None = None
    npc_name: str
    response: str
    contest_roll: str | None = None


class NPCTurnEntry(BaseModel):
    """One NPC's autonomous action; ``npc_uuid`` and ``npc_name`` work as in :class:`DialogueEntry`."""

    npc_uuid: UUID4 | None = None
    npc_name: str
    action: str
    action_type: str


class WaitContext(BaseModel):
    """Ambient motion for a WAIT turn: open threads here, who is on shift, and what is about to happen."""

    model_config = ConfigDict(arbitrary_types_allowed=True)

    active_threads: list[WorldThread] = Field(default_factory=list)
    on_shift_npcs: list[str] = Field(default_factory=list)
    imminent_events: list[str] = Field(default_factory=list)
    hours_waited: float = Field(default_factory=float)


class TurnOutputs(BaseModel):
    """Everything one turn produced.

    ``witnessed_events`` feeds the NPC-turn prompts and is deliberately not narrated: ``npc_turns`` and
    ``object_interactions`` already show both sides of it. ``intent`` is the player's stated goal,
    which the Narrator honors, acknowledging a contradiction when the turn drifted from it.
    """

    wait: bool = False
    wait_reason: str | None = None
    wait_context: WaitContext | None = None
    scene: Scene | None = None
    new_npcs: list[str] = Field(default_factory=list)
    dialogue: list[DialogueEntry] = Field(default_factory=list)
    item_examination: list[str] = Field(default_factory=list)
    object_interactions: list[str] = Field(default_factory=list)
    npc_turns: list[NPCTurnEntry] = Field(default_factory=list)
    npc_departures: list[str] = Field(default_factory=list)
    completed_events: list[str] = Field(default_factory=list)
    witnessed_events: list[WitnessedAggression] = Field(default_factory=list)
    intent: str | None = None
