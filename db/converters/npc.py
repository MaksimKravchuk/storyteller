"""NPCCard ↔ DB row converters, including the relationships field."""

from __future__ import annotations

import re
from collections.abc import Mapping
from typing import Any

from db.converters._common import entity_kwargs, entity_row, model_to_row, models_to_rows, row_to_model
from models.goal import Goal
from models.npc_card import NPCCard
from models.relationship import Relationship, RelationshipKind
from models.values_vector import ValuesVector

_HOSTILITY_RE = re.compile(
    r"(?:^|[^a-zA-Z])(?:kill|murder|murderous|harm|wound|enemy|rival|foe|vendetta|vengeance|hostile)(?:[^a-zA-Z]|$)",
    re.IGNORECASE,
)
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
        **entity_row(npc, game_state_id, _FIELDS, ("location_id",)),
        "inventory": models_to_rows(npc.inventory),
        "relationships": models_to_rows(npc.relationships),
        "values_vector": model_to_row(npc.values_vector),
        "life_goal": model_to_row(npc.life_goal),
        "tactical_goal": model_to_row(npc.tactical_goal),
    }


def row_to_npc(row: Mapping[str, Any]) -> NPCCard:
    return NPCCard(
        relationships=row_to_relationships(row["relationships"]),
        values_vector=ValuesVector.model_validate(row.get("values_vector") or {}),
        life_goal=row_to_model(Goal, row.get("life_goal")),
        tactical_goal=row_to_model(Goal, row.get("tactical_goal")),
        **entity_kwargs(row, (*_FIELDS, "inventory", "location_id")),
    )
