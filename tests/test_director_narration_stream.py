"""Consumer-seam test: the Director always lets the Narrator stream its prose live."""

from __future__ import annotations

from unittest.mock import AsyncMock

import allure
import pytest

from models.scene import Scene
from tests import _cast_helpers, director_helpers
from tests._factories import make_game_state
from tests._uuid_helpers import make_uuid

pytestmark = [
    allure.epic("Narrative Delivery"),
    allure.feature("Live turn stream"),
    pytest.mark.asyncio,
]


@allure.story("Director seam")
@allure.title("The turn cycle asks the Narrator to stream live even on a new-scene turn")
async def test_new_scene_narration_streams_live() -> None:
    narrator = AsyncMock()
    narrator.execute.return_value = "Mist rolls in."
    scene_builder = director_helpers.make_mock_agent(Scene(location_id=make_uuid("quay"), description="A misty quay."))
    stage = _cast_helpers.build_stage(make_game_state(), narrator=narrator, scene_builder=scene_builder)

    narrated = await _cast_helpers.run_turn(stage, director_helpers.route_plan("MOVE"), "look")

    assert narrated == "Mist rolls in."
    awaited = narrator.execute.await_args
    assert awaited.kwargs["input_data"].scene is not None
    context = narrator.execute.await_args.kwargs["context"]
    assert context["stream_live"] is True
