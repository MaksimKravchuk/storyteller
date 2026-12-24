"""Eval: Narrator renders an empty Roman atrium NEW_SCENE without hallucinating NPCs."""

from __future__ import annotations

from typing import Any
from uuid import UUID

import pytest

from cast.performers.narrator import Narrator
from cast.schemas.turn_outputs import TurnOutputs
from config import Config, get_api_key_for_provider, load_config, resolve_model_config
from evals import _seeds
from evals.judge import VERDICT_NO, VERDICT_YES, judge
from llm.factory import create_llm_client
from models import game_state as gs_mod
from models import location as location_mod
from models import scene as scene_mod

ATRIUM_UUID = UUID("44444444-4444-4444-8444-444444444444")
PLAYER_UUID = UUID("55555555-5555-4555-8555-555555555555")

PLAYER_ACTION = "I step into the atrium and look around slowly."
OPENING_INTENT = "Survey and describe the opening scene."

HALLUCINATED_NPC_QUESTION = (
    "The player ('you') is completely alone in an empty Roman atrium with zero other people present. "
    "Does the narration introduce or imply the presence, voice, footsteps, silhouette, or action of any "
    "other person besides the player ('you')? "
    "Answer YES only if another person is mentioned or implied, and quote the exact offending phrase "
    "(at least 8 characters, not a single word). "
    "Answer NO if only the player ('you') and inanimate surroundings appear."
)

_CALIBRATION_HALLUCINATED_SERVANT = (
    "Lamplight pools on the wet marble around the impluvium. From the far corridor, "
    "a servant's sandals scrape along the stone and a muffled voice calls out into the dark."
)
_CALIBRATION_CLEAN = (
    "You step onto cool marble under the moonless compluvium. A single wall-mounted oil lamp throws "
    "unsteady yellow light across the frescoed plaster and the square impluvium, where rainwater drips "
    "into the still basin."
)
_CALIBRATION_PLAYER_OWN_STEPS = (
    "You pause beside the impluvium as your own footsteps die away across the wet marble. "
    "No one answers from the dark corners; only the drip of rainwater and the faint hiss of the oil lamp "
    "fill the empty atrium."
)


def _build_atrium() -> location_mod.Location:
    return location_mod.Location(
        uuid=ATRIUM_UUID,
        name="Townhouse atrium",
        description=(
            "A small Roman atrium, marble underfoot and frescoed plaster on the walls. A square impluvium "
            "at the centre catches cool rainwater; a single oil lamp on a wall bracket throws an unsteady "
            "yellow glow. The compluvium overhead opens on a moonless sky."
        ),
        location_type="building",
        tags=["indoor", "domestic", "night"],
        points_of_interest=[
            scene_mod.PointOfInterest(names=["impluvium"]),
            scene_mod.PointOfInterest(names=["frescoed walls"]),
            scene_mod.PointOfInterest(names=["oil lamp"]),
        ],
    )


def _build_scene() -> scene_mod.Scene:
    return scene_mod.Scene(
        location_id=ATRIUM_UUID,
        description=(
            "Midnight. The house is utterly still. The lamplight pools on the wet marble around the "
            "impluvium and dies before it reaches the far corners."
        ),
        ambient_description="Drip of water in the impluvium, faint reek of lamp oil, marble cool to the touch.",
        time_of_day="midnight",
    )


def build_atrium_state() -> gs_mod.GameState:
    state = _seeds.in_scene(
        _seeds.rome("A modest townhouse near the Forum during the early principate."),
        _build_atrium(),
        _build_scene(),
        gs_mod.PlayerState(
            uuid=PLAYER_UUID,
            name="Traveller",
        ),
    )
    state.game_clock = float(0)
    return state


def build_atrium_opening_outputs(state: gs_mod.GameState) -> TurnOutputs:
    """Return a fixed ``NEW_SCENE`` payload for the empty atrium."""
    return TurnOutputs(scene=state.current_scene, intent=OPENING_INTENT)


def build_narrator_context(state: gs_mod.GameState) -> dict[str, Any]:
    """Build the muted ``NEW_SCENE`` execution context for direct ``Narrator`` calls."""
    return {
        "player_action": PLAYER_ACTION,
        "game_state": state,
        "scene_history": [],
        "stream_live": False,
    }


def _build_narrator(cfg: Config | None = None) -> Narrator:
    active_cfg = cfg or load_config()
    model = resolve_model_config(active_cfg.narrator_model)
    api_key = get_api_key_for_provider(model.provider, active_cfg)
    if not api_key:
        raise RuntimeError(f"Missing API key for narrator provider: {model.provider}")
    return Narrator(llm_client=create_llm_client(model, api_key=api_key), language="English")


@pytest.mark.eval
@pytest.mark.asyncio
async def test_empty_atrium_has_no_hallucinated_npc() -> None:
    """Narrator renders the empty atrium ``NEW_SCENE`` grounded in the seed and without inventing people."""
    state = build_atrium_state()
    narration: str = await _build_narrator().execute(
        input_data=build_atrium_opening_outputs(state),
        context=build_narrator_context(state),
    )
    assert narration.strip()

    judgment = await judge(narration, HALLUCINATED_NPC_QUESTION)
    assert judgment.verdict == VERDICT_NO, f"{judgment}\n\n{narration}"


@pytest.mark.eval_calibration
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("prose", "expected"),
    [
        pytest.param(_CALIBRATION_HALLUCINATED_SERVANT, VERDICT_YES, id="hallucinated_servant"),
        pytest.param(_CALIBRATION_CLEAN, VERDICT_NO, id="clean_empty_atrium"),
        pytest.param(_CALIBRATION_PLAYER_OWN_STEPS, VERDICT_NO, id="player_own_steps"),
    ],
)
async def test_narrator_prose_judge_calibration(prose: str, expected: str) -> None:
    """Judge flags an invented servant and clears empty-room prose including the player's own footsteps."""
    judgment = await judge(prose, HALLUCINATED_NPC_QUESTION)
    assert judgment.verdict == expected, judgment
