"""Per-turn witnessed-aggression record shared by the NPC turn and the Director."""

from __future__ import annotations

from uuid import UUID

from pydantic import BaseModel, ConfigDict

WITNESS_MOOD_THREATENED = "threatened"
WITNESS_KIND_OBJECT_SMASH = "object_smash"
WITNESS_KIND_NPC_ATTACK = "npc_attack"


class WitnessedAggression(BaseModel):
    """Aggressive player behaviour the NPCs on stage saw this turn."""

    model_config = ConfigDict(frozen=True)

    kind: str
    target: str
    location_id: UUID | None
    description: str
