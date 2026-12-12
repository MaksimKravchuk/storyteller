"""Shared domain-object factories and LLM stubs for unit tests."""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock
from uuid import UUID

from knowledge.graph import KnowledgeGraph
from llm.message import LLMResponse
from models.game_state import GameState
from models.npc_card import NPCCard
from models.scene import Scene, SceneNPC
from models.setting import Setting
from tests._uuid_helpers import make_uuid

_TEST_MODEL = "test-model"


def make_setting(**fields: Any) -> Setting:
    """Build a minimal Rome ``Setting``; ``fields`` override the defaults."""
    defaults: dict[str, Any] = {"name": "Rome", "time_period": "1 AD", "region": "Italy", "summary": ""}
    return Setting(**{**defaults, **fields})


def make_game_state(*, game_time: str | None = None, **fields: Any) -> GameState:
    """Build a ``GameState`` over a minimal Rome setting and an empty knowledge graph."""
    state = GameState(setting=make_setting(), knowledge_graph=KnowledgeGraph(), **fields)
    if game_time is not None:
        state.game_time = game_time
    return state


def make_npc(
    npc_uuid: UUID,
    name: str,
    *,
    mood: str | None = None,
    status: str | None = None,
    **fields: Any,
) -> NPCCard:
    """Build an ``NPCCard`` pinned to ``npc_uuid``; mood/status are set only when given."""
    npc = NPCCard(name=name, **{"occupation": "test", **fields})
    npc.uuid = npc_uuid
    if mood is not None:
        npc.current_mood = mood
    if status is not None:
        npc.physical_status = status
    return npc


def make_scene(*npc_uuids: UUID, description: str = "The bustling Forum.", **fields: Any) -> Scene:
    """Build a ``Scene`` with one ``SceneNPC`` per uuid; ``location_id`` defaults to a fresh uuid."""
    return Scene(
        description=description,
        npcs_present=[SceneNPC(role="npc", uuid=npc_uuid) for npc_uuid in npc_uuids],
        **{"location_id": make_uuid("forum"), **fields},
    )


def make_mock_llm_client(body: str = "test response") -> AsyncMock:
    """Build an ``AsyncMock`` LLM client whose ``send_message`` returns a canned ``LLMResponse``."""
    client = AsyncMock()
    client.model = _TEST_MODEL
    client.send_message = AsyncMock(
        return_value=LLMResponse(
            body=body,
            model=_TEST_MODEL,
            usage={"prompt_tokens": 10, "completion_tokens": 5},
        ),
    )
    return client
