"""Emotional charge presets, value-axis signatures, and read-time decay (deterministic, no LLM).

A charge is ``base_valence`` in ``[-1, 1]``, ``base_intensity`` in ``[0, 1]`` before decay, and a
``category`` keyed into :data:`AXIS_SIGNATURES`. Each witness colours the valence by its own values
vector at read time, so one shared node feels different per witness. Decay only attenuates intensity.
"""

from __future__ import annotations

from types import MappingProxyType
from typing import NamedTuple

RECENCY_TAU_HOURS = 72.0
_FLOAT_ZERO = float(0)
_FULL_RECENCY = float(1)
_VALENCE_MIN = float(-1)
_VALENCE_MAX = float(1)

_FULL = float(1)
_HALF = 0.5
_COMBAT_VALENCE = -0.8
_COMBAT_INTENSITY = 0.85
_RETALIATION_VALENCE = -0.6
_RETALIATION_INTENSITY = 0.85
_ROUTINE_VALENCE = _FLOAT_ZERO
_ROUTINE_INTENSITY = 0.2

# Must match the field names on :class:`models.values_vector.ValuesVector`.
LAW = "law"
KINSHIP = "kinship"
HONOR = "honor"
WEALTH = "wealth"
FAITH = "faith"
VALOR = "valor"
TRADITION = "tradition"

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
AXIS_SIGNATURES: MappingProxyType[str, MappingProxyType[str, float]] = MappingProxyType(
    {
        VIOLENCE: MappingProxyType({LAW: -_FULL, VALOR: -_HALF, KINSHIP: -_HALF}),
        RETALIATION_CATEGORY: MappingProxyType({VALOR: _HALF, LAW: -_HALF}),
        ROUTINE: MappingProxyType({}),
    },
)

# Presets — names mirror :mod:`knowledge.salience`.
COMBAT = ChargePreset(base_valence=_COMBAT_VALENCE, base_intensity=_COMBAT_INTENSITY, category=VIOLENCE)
RETALIATION = ChargePreset(
    base_valence=_RETALIATION_VALENCE,
    base_intensity=_RETALIATION_INTENSITY,
    category=RETALIATION_CATEGORY,
)
ROUTINE_DIALOGUE = ChargePreset(base_valence=_ROUTINE_VALENCE, base_intensity=_ROUTINE_INTENSITY, category=ROUTINE)
NEUTRAL = ChargePreset(base_valence=_FLOAT_ZERO, base_intensity=_FLOAT_ZERO, category=NEUTRAL_CATEGORY)


def decayed_intensity(charge_intensity: float, timestamp: float | None, now: float) -> float:
    """Attenuate ``charge_intensity`` by linear recency decay against the absolute game clock ``now``."""
    return charge_intensity * recency_factor(timestamp, now)


def recency_factor(timestamp: float | None, now: float) -> float:
    """Linear recency in ``[0, 1]`` over :data:`RECENCY_TAU_HOURS`; ``None`` timestamps score zero."""
    if timestamp is None:
        return _FLOAT_ZERO
    age = max(_FLOAT_ZERO, now - timestamp)
    return max(_FLOAT_ZERO, _FULL_RECENCY - age / RECENCY_TAU_HOURS)


def values_adjusted_valence(base_valence: float, category: str, value_weights: object) -> float:
    """Add the category signature · witness value weights to ``base_valence``, clamped to ``[-1, 1]``.

    ``value_weights`` is duck-typed so the knowledge layer need not import the model.
    """
    signature = AXIS_SIGNATURES.get(category)
    if not signature:
        return _clamp_valence(base_valence)
    return _clamp_valence(base_valence + _axis_gain(signature, value_weights))


def _axis_gain(signature: MappingProxyType[str, float], value_weights: object) -> float:
    """Dot product of an axis signature with a witness's value weights."""
    return sum(_axis_term(value_weights, pair) for pair in signature.items())


def _axis_term(value_weights: object, axis_relevance: tuple[str, float]) -> float:
    axis, relevance = axis_relevance
    return float(getattr(value_weights, axis, _FLOAT_ZERO)) * relevance


def _clamp_valence(raw_valence: float) -> float:
    return max(_VALENCE_MIN, min(_VALENCE_MAX, raw_valence))
