"""Per-turn witnessed-aggression record shared by the NPC turn and the Director."""

from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel, ConfigDict

WITNESS_MOOD_THREATENED = "threatened"
WITNESS_KIND_OBJECT_SMASH = "object_smash"
WITNESS_KIND_NPC_ATTACK = "npc_attack"


class WitnessedAggression(BaseModel):
    """A per-turn record of aggressive player behaviour witnessed by NPCs.

    Attached to :class:`cast.schemas.turn_outputs.TurnOutputs` so it
    flows through the Director's turn pipeline. Frozen because the
    payload is a snapshot of a single turn and must not mutate between
    the object-interaction branch and the NPC-turn resolver.
    """

    model_config = ConfigDict(frozen=True)

    kind: str
    target: str
    location_id: UUID | None
    description: str
