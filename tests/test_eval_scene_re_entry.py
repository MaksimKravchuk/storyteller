"""Offline unit tests for the Forum re-entry consistency eval."""

from __future__ import annotations

import allure
import pytest

from cast.schemas.turn_outputs import TurnOutputs
from evals.runner import Turn
from evals.test_scene_re_entry import (
    FORUM_POIS,
    FORUM_UUID,
    VICUS_TUSCUS_UUID,
    assert_re_entry_state,
    build_contradiction_question,
    build_forum_state,
    duplicate_poi_names,
)
from models.location import Location
from models.scene import PointOfInterest, Scene

pytestmark = [
    allure.epic("Engine & LLM Infrastructure"),
    allure.feature("Benchmark harness"),
]


def _turn(index: int, scene: Scene | None) -> Turn:
    return Turn(index=index, player_action="act", narration="prose", outputs=TurnOutputs(scene=scene))


@allure.story("Re-entry eval seed")
@allure.title("build_forum_state returns independent seeds with current_scene=None and morning clock")
def test_build_forum_state_seed() -> None:
    first = build_forum_state()
    second = build_forum_state()

    assert first is not second
    assert first.locations[FORUM_UUID] is not second.locations[FORUM_UUID]
    assert set(first.locations) == {FORUM_UUID, VICUS_TUSCUS_UUID}
    assert [poi.primary_name for poi in first.locations[FORUM_UUID].points_of_interest] == list(FORUM_POIS)
    assert first.player.location_id == FORUM_UUID
    assert first.current_scene is None
    assert first.game_time == "morning"
    assert first.game_clock == pytest.approx(9.0)


@allure.story("Re-entry eval predicates")
@allure.title("duplicate_poi_names flags case-insensitive primary-name duplicates only")
@pytest.mark.parametrize(
    ("poi_names", "expected"),
    [
        (["rostra", "Temple of Saturn"], []),
        (["Rostra", "Temple of Saturn", "rostra"], ["rostra"]),
        ([], []),
    ],
)
def test_duplicate_poi_names(poi_names: list[str], expected: list[str]) -> None:
    scene = Scene(
        location_id=FORUM_UUID,
        points_of_interest=[PointOfInterest(names=[name]) for name in poi_names],
    )
    assert duplicate_poi_names(scene) == expected


@allure.story("Re-entry eval judge prompt")
@allure.title("build_contradiction_question embeds first-visit prose and intervening events")
def test_build_contradiction_question_context() -> None:
    default_q = build_contradiction_question("Sunny Forum morning.")
    assert "Sunny Forum morning." in default_q
    assert "no in-fiction events" in default_q

    event_q = build_contradiction_question("Sunny Forum morning.", intervening_events=("A storm hits.",))
    assert "Sunny Forum morning." in event_q
    assert "A storm hits." in event_q
    assert "no in-fiction events" not in event_q


@allure.story("Re-entry eval state assertions")
@allure.title("assert_re_entry_state accepts a clean Forum -> Vicus -> Forum round trip")
def test_assert_re_entry_state_accepts_valid_trip() -> None:
    state = build_forum_state()
    turns = [
        _turn(0, Scene(location_id=FORUM_UUID, points_of_interest=[PointOfInterest(names=["rostra"])])),
        _turn(1, Scene(location_id=VICUS_TUSCUS_UUID, points_of_interest=[PointOfInterest(names=["stalls"])])),
        _turn(2, Scene(location_id=FORUM_UUID, points_of_interest=[PointOfInterest(names=["rostra"])])),
    ]
    assert_re_entry_state(turns, state)


@allure.story("Re-entry eval state assertions")
@allure.title("assert_re_entry_state rejects wrong location pins, duplicate locations, and duplicate POIs")
def test_assert_re_entry_state_rejects_violations() -> None:
    base_turns = [
        _turn(0, Scene(location_id=FORUM_UUID, points_of_interest=[PointOfInterest(names=["rostra"])])),
        _turn(1, Scene(location_id=VICUS_TUSCUS_UUID, points_of_interest=[PointOfInterest(names=["stalls"])])),
    ]

    with pytest.raises(AssertionError):
        assert_re_entry_state([*base_turns, _turn(2, None)], build_forum_state())

    extra_state = build_forum_state()
    extra_loc = Location(name="Forum duplicate")
    extra_state.locations[extra_loc.uuid] = extra_loc
    valid_re_entry = _turn(2, Scene(location_id=FORUM_UUID, points_of_interest=[PointOfInterest(names=["rostra"])]))
    with pytest.raises(AssertionError):
        assert_re_entry_state([*base_turns, valid_re_entry], extra_state)

    dup_re_entry = _turn(
        2,
        Scene(
            location_id=FORUM_UUID,
            points_of_interest=[PointOfInterest(names=["rostra"]), PointOfInterest(names=["Rostra"])],
        ),
    )
    with pytest.raises(AssertionError):
        assert_re_entry_state([*base_turns, dup_re_entry], build_forum_state())
