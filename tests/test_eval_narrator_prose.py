"""Offline checks for the Narrator empty-atrium prose eval seam."""

from __future__ import annotations

import allure
import pytest

from evals import test_narrator_prose as prose_eval
from tests import _cast_helpers

pytestmark = [
    allure.epic("Narrative Delivery"),
    allure.feature("Narrator"),
]


@allure.story("Empty-atrium prose eval seam")
@allure.title("Narrator receives a NEW_SCENE prompt for the empty atrium with seeded POIs and no people")
@pytest.mark.asyncio
async def test_narrator_receives_empty_atrium_new_scene() -> None:
    state = prose_eval.build_atrium_state()
    outputs = prose_eval.build_atrium_opening_outputs(state)
    narrator = _cast_helpers.make_narrator("You stand beside the cool marble impluvium beneath the oil lamp.")

    assert state.npcs == {}
    assert state.current_scene is not None
    assert state.current_scene.npcs_present == []

    await narrator.execute(input_data=outputs, context=prose_eval.build_narrator_context(state))
    prompt_body = _cast_helpers.last_user_message(narrator)

    _cast_helpers.assert_markers(
        prompt_body,
        present=(
            "Scene type: NEW_SCENE",
            "Scene: Midnight. The house is utterly still.",
            "Atmosphere: Drip of water in the impluvium",
            "Notable things: impluvium, frescoed walls, oil lamp",
            prose_eval.OPENING_INTENT,
        ),
        absent=("People visible:",),
    )
