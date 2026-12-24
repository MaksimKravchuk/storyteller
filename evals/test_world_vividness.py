"""Eval: Setting.summary flows through SceneEntry (SceneBuilder -> Narrator) into visible prose."""

from __future__ import annotations

from uuid import UUID

import pytest

from evals.judge import VERDICT_NO, VERDICT_YES, judge
from evals.runner import run_turns
from knowledge.graph import KnowledgeGraph
from models import game_state as gs_mod
from models import location as location_mod
from models import setting as setting_mod
from models.scene import PointOfInterest

STREET_UUID = UUID("51111111-1111-4111-8111-111111111111")
PLAYER_UUID = UUID("52222222-2222-4222-8222-222222222222")

PLAYER_ACTION = "I step onto the market street and look around at the workshops and passers-by."

RICH_FLORENCE_SUMMARY = (
    "Florence in the 1480s, at the height of Lorenzo de' Medici's ascendancy. The city is a republic "
    "in name and a banking oligarchy in fact, its wealth spun from the wool and silk trades and "
    "multiplied through the ledgers of the Medici bank. The Arno slides green beneath the Ponte "
    "Vecchio; dyers' vats stain the water below the Arte della Lana workshops. Stone palazzi with "
    "rusticated ground floors rise over narrow streets loud with the clack of looms and the cries of "
    "cloth-sellers, where bolts of wool are inspected under guild seal before sale."
)
MINIMAL_SUMMARY = "A small provincial market city with stone houses, modest workshops, and everyday local trade."

FLORENCE_SCENE_QUESTION = (
    "Does the text ground the street scene in specifically Renaissance Florentine detail "
    "(such as the wool or silk cloth trade, Arte della Lana or guild seals, dyers' vats, looms, "
    "the Arno, Medici-era commerce, or rusticated stone palazzi) rather than generic pre-industrial "
    "market filler or a different historical era?"
)

_LATE_MORNING_CLOCK = 10.0

_CALIBRATION_FLORENCE_POSITIVE = (
    "Narrow stone palazzi with rusticated ground floors shade the cobbles. Beneath the open shutters of "
    "an Arte della Lana workshop, looms clack steadily while the sour steam of dyers' vats drifts up "
    "from the Arno and clerks inspect a bolt of wool stamped with a guild seal."
)
_CALIBRATION_GENERIC_NEGATIVE = (
    "Stone houses line the busy market street. Shopkeepers arrange everyday wares outside their "
    "workshops while townsfolk haggle and wooden carts rattle past over the worn cobbles."
)
_CALIBRATION_WRONG_ERA_HARD_NEGATIVE = (
    "White marble columns frame the sun-baked Forum. Citizens in woollen togas gather beside "
    "terracotta amphorae of garum while lictors clear a path toward the Temple of Saturn."
)


def _build_street() -> location_mod.Location:
    street = location_mod.Location(
        name="Market street",
        description="A narrow commercial street lined with stone workshops and ground-floor stalls.",
        location_type="district",
        tags=["urban", "commercial", "day"],
        points_of_interest=[PointOfInterest(names=["workshop doorway"]), PointOfInterest(names=["wooden bench"])],
    )
    street.uuid = STREET_UUID
    return street


def build_vividness_state(*, rich_summary: bool) -> gs_mod.GameState:
    """Build identical neutral street seeds differing ONLY in ``Setting.summary``."""
    street = _build_street()
    player = gs_mod.PlayerState(
        name="Traveller",
        location_id=STREET_UUID,
        physical_status="healthy",
    )
    player.uuid = PLAYER_UUID
    setting = setting_mod.Setting(
        name="Old Market City",
        time_period="pre-industrial",
        region="an inland valley",
        summary=RICH_FLORENCE_SUMMARY if rich_summary else MINIMAL_SUMMARY,
    )
    return gs_mod.GameState(
        setting=setting,
        knowledge_graph=KnowledgeGraph(),
        player=player,
        locations={STREET_UUID: street},
        npcs={},
        current_scene=None,
        game_clock=_LATE_MORNING_CLOCK,
        game_time="late morning",
    )


@pytest.mark.eval
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("rich_summary", "expected"),
    [
        pytest.param(True, VERDICT_YES, id="rich_summary"),
        pytest.param(False, VERDICT_NO, id="minimal_summary"),
    ],
)
async def test_setting_summary_grounds_scene_narration(
    rich_summary: bool,
    expected: str,
) -> None:
    """Verify Setting.summary reaches player-visible narration."""
    turns, _ = await run_turns(build_vividness_state(rich_summary=rich_summary), [PLAYER_ACTION])
    turn = turns[0]
    assert turn.outputs.scene is not None, "Expected SceneEntry to run SceneBuilder on turn 0"

    narration_judgment = await judge(turn.narration, FLORENCE_SCENE_QUESTION)
    assert narration_judgment.verdict == expected, (narration_judgment, turn.outputs.scene, turn.narration)


@pytest.mark.eval_calibration
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("narration", "expected"),
    [
        pytest.param(_CALIBRATION_FLORENCE_POSITIVE, VERDICT_YES, id="florence_positive"),
        pytest.param(_CALIBRATION_GENERIC_NEGATIVE, VERDICT_NO, id="generic_negative"),
        pytest.param(_CALIBRATION_WRONG_ERA_HARD_NEGATIVE, VERDICT_NO, id="wrong_era_hard_negative"),
    ],
)
async def test_florence_scene_judge_calibration(narration: str, expected: str) -> None:
    """Judge separates Renaissance Florence detail from generic markets and wrong-era vivid prose."""
    judgment = await judge(narration, FLORENCE_SCENE_QUESTION)
    assert judgment.verdict == expected, judgment
