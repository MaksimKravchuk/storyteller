"""Fixed seven-axis values vector — the basis for emotional charge weighting.

Positive means the NPC prizes the value, negative means they reject it. :mod:`cast.npc.emotional_memory`
reads the axes against :data:`knowledge.charge.AXIS_SIGNATURES`, whose keys must match these field names.
"""

from __future__ import annotations

from pydantic import Field

from models.base_model import StorytellerBase

_AXIS_FIELD = Field(default=0.0, ge=-1.0, le=1.0)


class ValuesVector(StorytellerBase):
    """A character's weighting of what they care about, across seven axes."""

    law: float = _AXIS_FIELD
    kinship: float = _AXIS_FIELD
    honor: float = _AXIS_FIELD
    wealth: float = _AXIS_FIELD
    faith: float = _AXIS_FIELD
    valor: float = _AXIS_FIELD
    tradition: float = _AXIS_FIELD
