"""Deterministic emotional-state derivation for NPCs (no LLM).

Reads the *unfiltered* personal-memory set an NPC holds (via
:meth:`knowledge.graph.KnowledgeGraph.personal_memories_for`, never the
education/scope-filtered query path, so an NPC's own traces are never
invisible to its own feelings), applies lazy read-time charge decay and
the NPC's values vector, and produces a mood label plus relationship
drift toward every subject it holds charged memories about.

* Mood derivation — :func:`derive_mood`: the aggregate of decayed,
  per-witness-valenced charges is squashed with ``tanh`` and mapped onto
  the hostility intensity ladder (:data:`cast.hostility._MOOD_INTENSITY`).
* Relationship drift — :func:`drift_relationships` nudges each
  :class:`~models.relationship.Relationship` by accumulated valence; only
  affective kinds drift, structural kinds (KIN/SUBORDINATE/SUPERIOR) keep
  their kind, and a dead-band gives hysteresis. :func:`shift_relationship`
  is the one-step discrete variant used by social consequences.

See the emotional-memory decision record.
"""

from __future__ import annotations

import math
from collections import defaultdict
from typing import TYPE_CHECKING
from uuid import UUID

from cast.hostility import apply_derived_mood
from knowledge import charge as charge_presets
from models.relationship import Relationship, RelationshipKind

if TYPE_CHECKING:
    from knowledge.graph import KnowledgeGraph
    from knowledge.node import KnowledgeNode
    from models.npc_card import NPCCard
    from models.values_vector import ValuesVector

_NEUTRAL_MOOD = "neutral"
# tanh scale squashing a raw charge aggregate into (-1, 1). Shared by the
# relationship-drift module so mood and drift stay on the same curve.
MOOD_SATURATION = 2.0
_FLOAT_ZERO = float(0)

# Negative-aggregate ladder, strongest first: a squashed score at or below
# a threshold maps to that hostile label. Cuts are even 0.125 steps so the
# seven hostile rungs of ``_MOOD_INTENSITY`` are evenly reachable.
_NEGATIVE_BANDS: tuple[tuple[float, str], ...] = (
    (-0.875, "enraged"),
    (-0.75, "furious"),
    (-0.625, "hostile"),
    (-0.5, "angry"),
    (-0.375, "threatened"),
    (-0.25, "irritated"),
    (-0.125, "suspicious"),
)
_HAPPY_THRESHOLD = 0.5
_CONTENT_THRESHOLD = 0.125


def derive_mood(npc: NPCCard, memories: list[KnowledgeNode], now: float) -> str:
    """Map the NPC's decayed, values-coloured memory charge onto a mood label."""
    return _mood_label(_mood_aggregate(npc.values_vector, memories, now))


def has_emotional_signal(memories: list[KnowledgeNode], now: float) -> bool:
    """Report whether any memory still carries non-decayed emotional intensity."""
    return any(
        charge_presets.decayed_intensity(memory.charge_intensity, memory.timestamp, now) > 0 for memory in memories
    )


def memory_contribution(value_weights: ValuesVector, memory: KnowledgeNode, now: float) -> float:
    """Salience-weighted, decayed, values-coloured signed contribution of one memory."""
    decayed = charge_presets.decayed_intensity(memory.charge_intensity, memory.timestamp, now)
    if decayed == 0:
        return _FLOAT_ZERO
    witness_valence = charge_presets.values_adjusted_valence(memory.valence, memory.charge_category, value_weights)
    return memory.salience * decayed * witness_valence


def _mood_aggregate(value_weights: ValuesVector, memories: list[KnowledgeNode], now: float) -> float:
    total = sum(memory_contribution(value_weights, memory, now) for memory in memories)
    return math.tanh(total / MOOD_SATURATION)


def _mood_label(score: float) -> str:
    for threshold, label in _NEGATIVE_BANDS:
        if score <= threshold:
            return label
    if score >= _HAPPY_THRESHOLD:
        return "happy"
    if score >= _CONTENT_THRESHOLD:
        return "content"
    return _NEUTRAL_MOOD


_INTENSITY_MIN = -3
_INTENSITY_MAX = 3
_DRIFT_SCALE = 3.0  # maps squashed per-subject valence (-1..1) onto ±3
_HYSTERESIS = 0.6  # min |target - stored| before stored intensity moves

_RIVAL_FLOOR = -1
_NEUTRAL_LEVEL = 0
_FRIEND_LEVEL = 1
_ENEMY_CEILING = -2

_AFFECTIVE_KINDS = frozenset(
    (
        RelationshipKind.NEUTRAL,
        RelationshipKind.FRIEND,
        RelationshipKind.ALLY,
        RelationshipKind.RIVAL,
        RelationshipKind.ENEMY,
    ),
)


def drift_relationships(
    npc: NPCCard,
    memories: list[KnowledgeNode],
    now: float,
    *,
    turn: int | None = None,
) -> None:
    """Nudge the NPC's relationship toward every subject of its charged memories."""
    for subject_id, valence_sum in _net_valence_by_subject(npc, memories, now).items():
        relationship = _ensure_relationship(npc, subject_id, turn)
        _apply_intensity(relationship, math.tanh(valence_sum / MOOD_SATURATION) * _DRIFT_SCALE)


def shift_relationship(npc: NPCCard, subject_id: UUID, delta: int, *, turn: int | None = None) -> None:
    """Step the NPC's relationship toward ``subject_id`` by ``delta`` for one discrete event.

    A witnessed harm or kindness is one whole-step move, clamped and
    re-banded like drift (structural kinds keep their kind).
    """
    relationship = _ensure_relationship(npc, subject_id, turn)
    _apply_intensity(relationship, relationship.intensity + delta)


def _net_valence_by_subject(npc: NPCCard, memories: list[KnowledgeNode], now: float) -> dict[UUID, float]:
    totals: dict[UUID, float] = defaultdict(float)
    for memory in memories:
        subject_id = memory.subject_id
        if subject_id is None or subject_id == npc.uuid:
            continue
        if memory.charge_intensity == 0:
            # A neutral dialogue-summary memory carries a subject_id but no
            # original emotional charge. Folding it in would seed the subject
            # into ``totals`` with a zero contribution, materializing a
            # spurious NEUTRAL relationship — or relaxing a real RIVAL/ENEMY
            # back to neutral — with no charged evidence behind it. Genuinely
            # charged memories (intensity > 0) still pass even once decayed to
            # zero, so a faded grudge can legitimately relax.
            continue
        totals[subject_id] += memory_contribution(npc.values_vector, memory, now)
    return totals


def _ensure_relationship(npc: NPCCard, subject_id: UUID, turn: int | None) -> Relationship:
    target_uuid = str(subject_id)
    for relationship in npc.relationships:
        if relationship.target_uuid == target_uuid:
            return relationship
    created = Relationship(
        target_uuid=target_uuid,
        kind=RelationshipKind.NEUTRAL,
        intensity=0,
        established_turn=turn,
    )
    npc.relationships.append(created)
    return created


def _apply_intensity(relationship: Relationship, target: float) -> None:
    if abs(target - relationship.intensity) < _HYSTERESIS:
        return
    new_intensity = max(_INTENSITY_MIN, min(_INTENSITY_MAX, round(target)))
    relationship.intensity = new_intensity
    relationship.kind = _kind_for_intensity(relationship.kind, new_intensity)


def _kind_for_intensity(current_kind: RelationshipKind, intensity: int) -> RelationshipKind:
    if current_kind not in _AFFECTIVE_KINDS:
        return current_kind
    return _affective_band(intensity)


def _affective_band(intensity: int) -> RelationshipKind:
    if intensity <= _ENEMY_CEILING:
        return RelationshipKind.ENEMY
    if intensity == _RIVAL_FLOOR:
        return RelationshipKind.RIVAL
    if intensity == _NEUTRAL_LEVEL:
        return RelationshipKind.NEUTRAL
    if intensity == _FRIEND_LEVEL:
        return RelationshipKind.FRIEND
    return RelationshipKind.ALLY


def apply_emotional_state(
    npc: NPCCard,
    graph: KnowledgeGraph,
    now: float,
    *,
    turn: int | None = None,
) -> str:
    """Derive and apply this NPC's mood + relationship drift, returning the mood.

    Mood is only written when the NPC has live (non-decayed) emotional
    signal, so a memory-less or fully-decayed NPC keeps the mood the
    scene/LLM assigned rather than being flattened to neutral.
    """
    memories = graph.personal_memories_for(npc.uuid)
    mood = derive_mood(npc, memories, now)
    if has_emotional_signal(memories, now):
        apply_derived_mood(npc, mood)
        # Carry the derived mood as a lower bound through the same-turn LLM
        # ``[MOOD:]`` update so an inattentive Actor cannot de-escalate the
        # deterministic mood before retaliation reads it — even when the
        # mechanical hostility floor is 0 (memory-only grudge).
        npc.emotional_mood_floor = mood
    else:
        # No live signal this turn: clear any stale floor so the LLM regains
        # free rein once a grudge has fully decayed.
        npc.emotional_mood_floor = None
    drift_relationships(npc, memories, now, turn=turn)
    return mood
