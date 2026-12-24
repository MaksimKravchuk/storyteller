"""NPCCard ↔ DB row converters, including the relationships field."""

from __future__ import annotations

import re
from typing import Any

from db.converters._common import entity_kwargs, entity_row, model_to_row, models_to_rows, row_to_model
from models.goal import Goal
from models.npc_card import NPCCard
from models.relationship import Relationship, RelationshipKind
from models.values_vector import ValuesVector

_HOSTILITY_KEYWORDS: frozenset[str] = frozenset(
    ("kill", "murder", "murderous", "harm", "wound", "enemy", "rival", "foe", "vendetta", "vengeance", "hostile"),
)
_HOSTILITY_RE = re.compile(
    r"(?:^|[^a-zA-Z])(?:{})(?:[^a-zA-Z]|$)".format("|".join(_HOSTILITY_KEYWORDS)),
    re.IGNORECASE,
)
_LIFE_GOAL = "life_goal"
_TACTICAL_GOAL = "tactical_goal"
_VALUES_VECTOR = "values_vector"
_LOCATION_ID = ("location_id",)
_FIELDS = (
    "name",
    "biography",
    "appearance",
    "short_descriptor",
    "occupation",
    "personality_traits",
    "speech_style",
    "knowledge_scope",
    "attributes",
    "inventory",
    "conversation_history",
    "current_mood",
    "physical_status",
    "hostility_level",
    "recent_hostile_actions",
)


def _legacy_relationship(target_uuid: str, note: str) -> Relationship:
    if _HOSTILITY_RE.search(note):
        return Relationship(target_uuid=target_uuid, kind=RelationshipKind.ENEMY, intensity=-3, note=note)
    return Relationship(target_uuid=target_uuid, kind=RelationshipKind.NEUTRAL, note=note)


def row_to_relationships(payload: list[Any] | dict[str, Any] | None) -> list[Relationship]:
    if not payload:
        return []
    if isinstance(payload, dict):
        # Legacy ``{target_uuid: label}`` shape, upcast on read.
        return [_legacy_relationship(target_uuid, label or "") for target_uuid, label in payload.items()]
    return [Relationship.model_validate(entry) for entry in payload]


def npc_to_row(npc: NPCCard, game_state_id: str) -> dict[str, Any]:
    return {
        **entity_row(npc, game_state_id, _FIELDS, _LOCATION_ID),
        "relationships": models_to_rows(npc.relationships),
        _VALUES_VECTOR: model_to_row(npc.values_vector),
        _LIFE_GOAL: model_to_row(npc.life_goal),
        _TACTICAL_GOAL: model_to_row(npc.tactical_goal),
    }


def row_to_npc(row) -> NPCCard:
    return NPCCard(
        relationships=row_to_relationships(row["relationships"]),
        values_vector=ValuesVector.model_validate(row.get(_VALUES_VECTOR) or {}),
        life_goal=row_to_model(Goal, row.get(_LIFE_GOAL)),
        tactical_goal=row_to_model(Goal, row.get(_TACTICAL_GOAL)),
        **entity_kwargs(row, _FIELDS, _LOCATION_ID),
    )
