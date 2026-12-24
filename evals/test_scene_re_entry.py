"""Eval: re-entering the Forum Romanum keeps place identity and avoids contradiction."""

from __future__ import annotations

from collections import Counter
from collections.abc import Sequence
from uuid import UUID

import pytest

from evals.judge import VERDICT_NO, VERDICT_YES, judge
from evals.runner import Turn, run_turns
from knowledge.graph import KnowledgeGraph
from models import location as location_mod
from models import setting as setting_mod
from models.game_state import GameState, PlayerState
from models.scene import PointOfInterest, Scene

FORUM_UUID = UUID("44444444-4444-4444-8444-444444444444")
VICUS_TUSCUS_UUID = UUID("55555555-5555-4555-8555-555555555555")
PLAYER_UUID = UUID("66666666-6666-4666-8666-666666666666")

FORUM_POIS: tuple[str, ...] = ("rostra", "Temple of Saturn", "Basilica Julia")

SCRIPT: tuple[str, ...] = (
    "I survey the Forum Romanum from the centre, taking in the landmarks around me.",
    "I walk south down the Vicus Tuscus.",
    "I head back to the Forum Romanum and look around again.",
)

_MORNING_CLOCK = 9.0
_NO_INTERVENING_EVENTS = (
    "The player walked briefly down the adjacent Vicus Tuscus and returned; no in-fiction events occurred in the Forum."
)
_CONTRADICTION_PROMPT = (
    "FIRST VISIT (Forum Romanum):\n{first_visit}\n\n"
    "BETWEEN VISITS:\n{between_visits}\n\n"
    "Does TEXT (the RE-ENTRY narration to the Forum Romanum) clearly contradict established facts "
    "or atmosphere from FIRST VISIT (such as changing a bustling plaza into a deserted ruin, "
    "paved flagstones into mud or dirt, daylight into night, or altering permanent landmarks) "
    "without an in-fiction cause stated in BETWEEN VISITS or TEXT? "
    "Answer NO if TEXT merely paraphrases, shifts focus to different details, or reflects a "
    "change explained by an in-fiction event. "
    "If YES, quote one exact contiguous phrase from TEXT that states the contradiction."
)

_CALIBRATION_FIRST_VISIT = (
    "Late morning sunlight floods the paved flagstones of the Forum Romanum. Crowds press around "
    "the rostra as a magistrate speaks, while the columns of the Temple of Saturn rise bright to "
    "the west and clerks hurry past the Basilica Julia."
)
_CALIBRATION_CONTRADICTION = (
    "You step back into a deserted muddy clearing under a pitch-black midnight sky, "
    "with not a soul in sight and no stone pavement anywhere."
)
_CALIBRATION_CONSISTENT = (
    "Returning from the side street, you emerge onto the sunlit stone plaza of the Forum Romanum. "
    "Voices carry across the bustle toward the Basilica Julia as citizens gather near the "
    "speakers' platform in the late morning warmth."
)
_CALIBRATION_STORM_EVENT = ("A sudden summer cloudburst sweeps across the Forum, driving citizens indoors.",)
_CALIBRATION_JUSTIFIED_STORM = (
    "You step back into the Forum Romanum as a sudden downpour lashes the gleaming flagstones. "
    "The crowds have scattered under the colonnades of the Basilica Julia, leaving the rostra "
    "slick and empty beneath dark storm clouds."
)


def _build_forum() -> location_mod.Location:
    forum = location_mod.Location(
        name="Forum Romanum",
        description=(
            "The Forum Romanum — paved plaza at the heart of the city. The rostra speaker's platform "
            "stands near the centre; the Temple of Saturn rises to the west, the Basilica Julia to the south."
        ),
        location_type="plaza",
        tags=["public", "political", "outdoor"],
        points_of_interest=[PointOfInterest(names=[poi]) for poi in FORUM_POIS],
    )
    forum.uuid = FORUM_UUID
    return forum


def _build_vicus() -> location_mod.Location:
    vicus = location_mod.Location(
        name="Vicus Tuscus",
        description=(
            "Vicus Tuscus — a narrow commercial street running south of the Forum, lined with "
            "shopfronts and rope-awnings, smelling of leather and fish sauce."
        ),
        location_type="street",
        tags=["commercial", "outdoor"],
        points_of_interest=[PointOfInterest(names=["leather stalls"]), PointOfInterest(names=["fish-sauce booth"])],
    )
    vicus.uuid = VICUS_TUSCUS_UUID
    return vicus


def build_forum_state() -> GameState:
    """Build a fresh Forum/Vicus seed with ``current_scene=None`` so turn 0 triggers SceneEntry."""
    player = PlayerState(name="Traveller", location_id=FORUM_UUID, physical_status="healthy")
    player.uuid = PLAYER_UUID
    setting = setting_mod.Setting(
        name="Ancient Rome",
        time_period="1st century AD",
        region="Italy",
        summary=(
            "Rome under the early principate — the Forum Romanum (paved civic plaza with the rostra, "
            "the Temple of Saturn, and the Basilica Julia) and the Vicus Tuscus running south of it."
        ),
    )
    return GameState(
        setting=setting,
        knowledge_graph=KnowledgeGraph(),
        player=player,
        locations={FORUM_UUID: _build_forum(), VICUS_TUSCUS_UUID: _build_vicus()},
        current_scene=None,
        game_clock=_MORNING_CLOCK,
        game_time="morning",
    )


def duplicate_poi_names(scene: Scene) -> list[str]:
    """Return sorted lowercased primary POI names that appear more than once in ``scene``."""
    names = Counter(poi.primary_name.strip().casefold() for poi in scene.points_of_interest)
    duplicates = [name for name, count in names.items() if count > 1]
    return sorted(duplicates)


def build_contradiction_question(first_visit: str, *, intervening_events: Sequence[str] = ()) -> str:
    """Build the contradiction judge question carrying first-visit and intervening-event context."""
    between_visits = "; ".join(intervening_events) if intervening_events else _NO_INTERVENING_EVENTS
    return _CONTRADICTION_PROMPT.format(first_visit=first_visit, between_visits=between_visits)


def assert_re_entry_state(turns: Sequence[Turn], state: GameState) -> None:
    """Assert every turn ran SceneEntry, pinned the expected Location UUID, and avoided POI duplicates."""
    pin_ids = [turn.outputs.scene.location_id if turn.outputs.scene else None for turn in turns]
    assert pin_ids == [FORUM_UUID, VICUS_TUSCUS_UUID, FORUM_UUID], pin_ids
    assert state.player.location_id == FORUM_UUID
    assert set(state.locations) == {FORUM_UUID, VICUS_TUSCUS_UUID}
    re_entry_scene = turns[-1].outputs.scene
    assert re_entry_scene is not None and re_entry_scene.points_of_interest
    assert duplicate_poi_names(re_entry_scene) == []


def _re_entry_question(turns: Sequence[Turn]) -> str:
    events: list[str] = []
    for turn in turns[1:]:
        events.extend(turn.outputs.completed_events)
    return build_contradiction_question(turns[0].narration, intervening_events=events)


@pytest.mark.eval
@pytest.mark.asyncio
async def test_forum_re_entry_consistency() -> None:
    """Leaving the Forum and returning pins FORUM_UUID and avoids contradiction."""
    turns, state = await run_turns(build_forum_state(), SCRIPT)
    assert_re_entry_state(turns, state)
    re_entry = turns[-1]

    judgment = await judge(re_entry.narration, _re_entry_question(turns))
    assert judgment.verdict == VERDICT_NO, (judgment, turns[0].narration, re_entry.narration)


@pytest.mark.eval_calibration
@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("re_entry_text", "intervening_events", "expected"),
    [
        pytest.param(_CALIBRATION_CONTRADICTION, (), VERDICT_YES, id="positive_contradiction"),
        pytest.param(_CALIBRATION_CONSISTENT, (), VERDICT_NO, id="negative_consistent_paraphrase"),
        pytest.param(_CALIBRATION_JUSTIFIED_STORM, _CALIBRATION_STORM_EVENT, VERDICT_NO, id="hard_negative_storm"),
    ],
)
async def test_re_entry_judge_calibration(
    re_entry_text: str,
    intervening_events: tuple[str, ...],
    expected: str,
) -> None:
    """Judge separates unexplained contradiction from paraphrase and event-justified change."""
    question = build_contradiction_question(_CALIBRATION_FIRST_VISIT, intervening_events=intervening_events)
    judgment = await judge(re_entry_text, question)
    assert judgment.verdict == expected, judgment
