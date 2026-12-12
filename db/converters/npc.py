"""NPCCard ↔ DB row converters, including the relationships field."""

from __future__ import annotations

import re

from db.converters._common import (
    COL_APPEARANCE,
    COL_GAME_STATE_ID,
    COL_ID,
    COL_INVENTORY,
    COL_LOCATION_ID,
    COL_NAME,
)
from db.converters._common import model_to_row, models_to_rows, row_to_model, uuid_to_text
from models.goal import Goal
from models.npc_card import NPCCard
from models.relationship import Relationship, RelationshipKind
from models.values_vector import ValuesVector

_HOSTILITY_KEYWORDS: frozenset[str] = frozenset(
    ("kill", "murder", "murderous", "harm", "wound", "enemy", "rival", "foe", "vendetta", "vengeance", "hostile"),
)
_HOSTILITY_RE = re.compile(
    r"(?:^|[^a-zA-Z])(?:{0})(?:[^a-zA-Z]|$)".format("|".join(_HOSTILITY_KEYWORDS)),
    re.IGNORECASE,
)


def _infer_kind(label: str) -> RelationshipKind:
    if _HOSTILITY_RE.search(label):
        return RelationshipKind.ENEMY
    return RelationshipKind.NEUTRAL


def _upcast_legacy(legacy: dict) -> list[Relationship]:
    rels: list[Relationship] = []
    for target_uuid, label in legacy.items():
        safe_label = label or ""
        kind = _infer_kind(safe_label)
        rels.append(
            Relationship(
                target_uuid=target_uuid,
                kind=kind,
                intensity=-3 if kind == RelationshipKind.ENEMY else 0,
                note=safe_label,
            )
        )
    return rels


def row_to_relationships(payload: list | dict | None) -> list[Relationship]:
    if not payload:
        return []
    if isinstance(payload, dict):
        return _upcast_legacy(payload)
    return [Relationship.model_validate(entry) for entry in payload]


def npc_to_row(npc: NPCCard, game_state_id: str) -> dict:
    return {
        COL_ID: npc.uuid,
        COL_GAME_STATE_ID: game_state_id,
        COL_NAME: npc.name,
        "biography": npc.biography,
        COL_APPEARANCE: npc.appearance,
        "short_descriptor": npc.short_descriptor,
        "occupation": npc.occupation,
        "personality_traits": npc.personality_traits,
        "speech_style": npc.speech_style,
        "knowledge_scope": npc.knowledge_scope,
        "attributes": npc.attributes,
        COL_INVENTORY: npc.inventory,
        COL_LOCATION_ID: uuid_to_text(npc.location_id),
        "relationships": models_to_rows(npc.relationships),
        "conversation_history": npc.conversation_history,
        "current_mood": npc.current_mood,
        "physical_status": npc.physical_status,
        "hostility_level": npc.hostility_level,
        "recent_hostile_actions": npc.recent_hostile_actions,
        "values_vector": model_to_row(npc.values_vector),
        "life_goal": model_to_row(npc.life_goal),
        "tactical_goal": model_to_row(npc.tactical_goal),
    }


def row_to_npc(row) -> NPCCard:
    return NPCCard(
        uuid=row[COL_ID],
        name=row[COL_NAME],
        biography=row["biography"],
        appearance=row[COL_APPEARANCE],
        short_descriptor=row["short_descriptor"],
        occupation=row["occupation"],
        personality_traits=row["personality_traits"],
        speech_style=row["speech_style"],
        knowledge_scope=row["knowledge_scope"],
        attributes=row["attributes"],
        inventory=row[COL_INVENTORY],
        location_id=row[COL_LOCATION_ID],
        relationships=row_to_relationships(row["relationships"]),
        conversation_history=row["conversation_history"],
        current_mood=row["current_mood"],
        physical_status=row["physical_status"],
        hostility_level=row["hostility_level"],
        recent_hostile_actions=row["recent_hostile_actions"],
        values_vector=ValuesVector.model_validate(row.get("values_vector") or {}),
        life_goal=row_to_model(Goal, row.get("life_goal")),
        tactical_goal=row_to_model(Goal, row.get("tactical_goal")),
    )
