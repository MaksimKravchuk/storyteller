"""Consumer-seam test: the Director always lets the Narrator stream its prose live."""

from __future__ import annotations

from unittest.mock import AsyncMock

import allure
import pytest

from cast.director.execution import PlanExecutor
from cast.schemas.turn_outputs import TurnOutputs
from models.scene import Scene
from tests._factories import make_game_state
from tests._uuid_helpers import make_uuid

pytestmark = [
    allure.epic("Narrative Delivery"),
    allure.feature("Live turn stream"),
    pytest.mark.asyncio,
]

_COLLABORATORS = (
    "events",
    "event_manager",
    "dialogue",
    "retaliation",
    "npc_turns",
    "npc_ticker",
    "memory_manager",
    "scene_builder",
    "npc_generator",
    "data_miner",
    "item_generator",
)


@allure.story("Director seam")
@allure.title("PlanExecutor asks the Narrator to stream live even on a new-scene turn")
async def test_new_scene_narration_streams_live() -> None:
    narrator = AsyncMock()
    narrator.execute.return_value = "Mist rolls in."
    executor = PlanExecutor(
        game_state=make_game_state(), narrator=narrator, **{name: AsyncMock() for name in _COLLABORATORS}
    )
    raw_outputs = TurnOutputs(scene=Scene(location_id=make_uuid("quay"), description="A misty quay."))

    assert await executor._narrate(raw_outputs, "look") == "Mist rolls in."
    context = narrator.execute.await_args.kwargs["context"]
    assert context["stream_live"] is True
