"""Emotional charge presets, value-axis signatures, and read-time decay (deterministic, no LLM).

A charge is ``base_valence`` in ``[-1, 1]``, ``base_intensity`` in ``[0, 1]`` before decay, and a
``category`` keyed into :data:`AXIS_SIGNATURES`. Each witness colours the valence by its own values
vector at read time, so one shared node feels different per witness. Decay only attenuates intensity.
"""

from __future__ import annotations

from collections.abc import Mapping
from types import MappingProxyType
from typing import TYPE_CHECKING, NamedTuple

if TYPE_CHECKING:
    from models.values_vector import ValuesVector

RECENCY_TAU_HOURS = 72.0

# The empty neutral category is also the ``KnowledgeNode`` field default.
NEUTRAL_CATEGORY = ""
VIOLENCE = "violence"
RETALIATION_CATEGORY = "retaliation"
ROUTINE = "routine"


class ChargePreset(NamedTuple):
    """A reusable emotional-charge stamp for a class of event."""

    base_valence: float
    base_intensity: float
    category: str


# Signed relevance of each event category to each value axis (``< 0`` = violates it).
# Keys must match the field names on :class:`models.values_vector.ValuesVector`.
AXIS_SIGNATURES: MappingProxyType[str, MappingProxyType[str, float]] = MappingProxyType(
    {
        VIOLENCE: MappingProxyType({"law": -1.0, "valor": -0.5, "kinship": -0.5}),
        RETALIATION_CATEGORY: MappingProxyType({"valor": 0.5, "law": -0.5}),
        ROUTINE: MappingProxyType({}),
    },
)

# Presets — names mirror :mod:`knowledge.salience`.
COMBAT = ChargePreset(base_valence=-0.8, base_intensity=0.85, category=VIOLENCE)
RETALIATION = ChargePreset(base_valence=-0.6, base_intensity=0.85, category=RETALIATION_CATEGORY)
ROUTINE_DIALOGUE = ChargePreset(base_valence=0.0, base_intensity=0.2, category=ROUTINE)
NEUTRAL = ChargePreset(base_valence=0.0, base_intensity=0.0, category=NEUTRAL_CATEGORY)


def decayed_intensity(charge_intensity: float, timestamp: float | None, now: float) -> float:
    """Attenuate ``charge_intensity`` by linear recency decay against the absolute game clock ``now``."""
    return charge_intensity * recency_factor(timestamp, now)


def recency_factor(timestamp: float | None, now: float) -> float:
    """Linear recency in ``[0, 1]`` over :data:`RECENCY_TAU_HOURS`; ``None`` timestamps score zero."""
    if timestamp is None:
        return 0.0
    age = max(0.0, now - timestamp)
    return max(0.0, 1.0 - age / RECENCY_TAU_HOURS)


def values_adjusted_valence(base_valence: float, category: str, value_weights: ValuesVector) -> float:
    """Add the category signature · witness value weights to ``base_valence``, clamped to ``[-1, 1]``."""
    signature: Mapping[str, float] = AXIS_SIGNATURES.get(category, {})
    gain = sum(getattr(value_weights, axis) * relevance for axis, relevance in signature.items())
    return max(-1.0, min(1.0, base_valence + gain))
