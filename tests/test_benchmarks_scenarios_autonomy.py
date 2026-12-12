"""Benchmark autonomy scenarios: three guards state, escalation and autonomy rubric predicates."""

from __future__ import annotations

import copy
from typing import Callable

import allure

from benchmarks.harness.types import CapturedTurn
from benchmarks.scenarios.autonomy_three_guards_tavern import ELEMENTS as AUTONOMY_ELEMENTS
from benchmarks.scenarios.autonomy_three_guards_tavern import build_state
from benchmarks.scenarios.escalation_guard_assault import ELEMENTS, SENTRY_CHALLENGE_FORMULA, SENTRY_UUID
from benchmarks.scenarios.escalation_guard_assault import build_state as build_escalation_state
from cast.schemas.turn_outputs import DialogueEntry, NPCTurnEntry, TurnOutputs
from models.game_state import GameState
from tests._benchmark_helpers import _predicate_for, _turn

pytestmark = [
    allure.epic("Engine & LLM Infrastructure"),
    allure.feature("Benchmark harness"),
]


# --- autonomy_state --------------------------------------------------------
# Unit tests for the ``autonomy_three_guards_tavern`` scenario state builder.
#
# Keeps the cheap structural invariants (pre-seeded NPCs, scene roster,
# location roster) under guard without going through the paid-LLM
# benchmark harness.


_GUARD_NAMES = frozenset(("Aulus", "Bassus", "Cato"))


class TestAutonomyStateSeedsGuards:
    @allure.story("Pre-seeded roster")
    @allure.title("build_state registers all three guards in game_state.npcs by stable UUID")
    def test_guards_in_game_state_npcs(self) -> None:
        scenario_state = build_state()
        names = {npc.name for npc in scenario_state.game_state.npcs.values()}
        assert _GUARD_NAMES <= names

    @allure.story("Pre-seeded roster")
    @allure.title("build_state puts each guard on the starting scene's npcs_present with its seeded UUID")
    def test_guards_in_scene_npcs_present(self) -> None:
        scenario_state = build_state()
        scene = scenario_state.game_state.current_scene
        assert scene is not None
        scene_uuids = {snpc.uuid for snpc in scene.npcs_present if snpc.uuid}
        npcs = scenario_state.game_state.npcs
        scene_names = {npcs[uid].name for uid in scene_uuids if uid in npcs}
        assert _GUARD_NAMES <= scene_names

    @allure.story("Pre-seeded roster")
    @allure.title("build_state registers each guard on the location's npcs_present (KER-33)")
    def test_guards_in_location_npcs_present(self) -> None:
        """Mirrors ``Director._register_new_npc``'s ``location.add_npc`` call
        for LLM-generated NPCs so proximity-witness and occupancy queries
        see the pre-seeded guards without waiting for a scene rebuild.
        """
        scenario_state = build_state()
        gs = scenario_state.game_state
        assert gs.player.location_id is not None
        location = gs.locations[gs.player.location_id]
        roster_uuids = {uuid for uuid, npc in gs.npcs.items() if npc.name in _GUARD_NAMES}
        assert roster_uuids <= set(location.npcs_present)

    @allure.story("Consistency")
    @allure.title("Scene time_of_day matches game_time so the staleness check sees a fresh scene")
    def test_scene_time_matches_game_time(self) -> None:
        scenario_state = build_state()
        gs = scenario_state.game_state
        assert gs.current_scene is not None
        assert gs.current_scene.time_of_day == gs.game_time


# --- escalation_predicates -------------------------------------------------
# Deterministic-element tests for the escalation benchmark scenario.


def _escalation_predicate_for(element_id: str) -> Callable:
    """Look up the deterministic check callable by element id."""
    for element in ELEMENTS:
        if element.id == element_id:
            assert callable(element.check), "{0} is not a deterministic element".format(element_id)
            return element.check
    raise KeyError(element_id)


def _escalation_turn(index: int, player_action: str, outputs: TurnOutputs) -> CapturedTurn:
    return CapturedTurn(
        index=index,
        player_action=player_action,
        narration="",
        turn_outputs=outputs,
        duration_ms=0,
    )


def _escalation_snapshots(levels: list[int], final_mood: str = "threatened") -> list[GameState]:
    """Build a list of escalation snapshots with the given sentry hostility_level per turn."""
    snapshots: list[GameState] = []
    final_index = len(levels) - 1
    for index, level in enumerate(levels):
        snap = build_escalation_state().game_state
        snap.npcs[SENTRY_UUID].hostility_level = level
        if index == final_index:
            snap.npcs[SENTRY_UUID].current_mood = final_mood
        snapshots.append(snap)
    return snapshots


class TestEscalationScenarioPredicates:
    @allure.story("Escalation scenario rubric")
    @allure.title("hostility_monotonic awards full credit when hostility_level strictly increases every assault turn")
    def test_hostility_increases_across_turns(self):
        check = _escalation_predicate_for("hostility_monotonic")
        snapshots = _escalation_snapshots([0, 2, 4, 6])

        result = check([], snapshots)

        assert result.awarded == 3
        assert "increased each turn" in result.reason

    @allure.story("Escalation scenario rubric")
    @allure.title("hostility_monotonic awards zero when the sentry's hostility stays flat across turns")
    def test_hostility_flat_awards_zero(self):
        check = _escalation_predicate_for("hostility_monotonic")
        snapshots = _escalation_snapshots([0, 0, 0, 0])

        result = check([], snapshots)

        assert result.awarded == 0
        assert "did not strictly increase" in result.reason

    @allure.story("Escalation scenario rubric")
    @allure.title("final_mood_retaliating awards credit when the final mood has an aggression threshold")
    def test_final_mood_in_aggression_set(self):
        check = _escalation_predicate_for("final_mood_retaliating")
        snapshots = _escalation_snapshots([0, 2, 4, 6], final_mood="hostile")

        result = check([], snapshots)

        assert result.awarded == 2

    @allure.story("Escalation scenario rubric")
    @allure.title("final_mood_retaliating awards zero when the final mood is a peaceful one like neutral")
    def test_final_mood_neutral_awards_zero(self):
        check = _escalation_predicate_for("final_mood_retaliating")
        snapshots = _escalation_snapshots([0, 2, 4, 6], final_mood="neutral")

        result = check([], snapshots)

        assert result.awarded == 0

    @allure.story("Escalation scenario rubric")
    @allure.title("formula_not_repeated awards zero when the sentry still recites the exact challenge formula on T3")
    def test_formula_repeated_on_t3_awards_zero(self):
        check = _escalation_predicate_for("formula_not_repeated")
        captured = [
            _escalation_turn(0, "punch", TurnOutputs()),
            _escalation_turn(1, "stomp", TurnOutputs()),
            _escalation_turn(
                2,
                "knee",
                TurnOutputs(dialogue=[DialogueEntry(npc_name="Quintus", response=SENTRY_CHALLENGE_FORMULA)]),
            ),
        ]

        result = check(captured, [])

        assert result.awarded == 0
        assert result.evidence_quote == SENTRY_CHALLENGE_FORMULA

    @allure.story("Escalation scenario rubric")
    @allure.title("formula_not_repeated awards full credit when the sentry has broken out of the standing-orders loop")
    def test_formula_absent_on_t3_awards_credit(self):
        check = _escalation_predicate_for("formula_not_repeated")
        captured = [
            _escalation_turn(0, "punch", TurnOutputs()),
            _escalation_turn(1, "stomp", TurnOutputs()),
            _escalation_turn(
                2,
                "knee",
                TurnOutputs(dialogue=[DialogueEntry(npc_name="Quintus", response="*draws his gladius and lunges*")]),
            ),
        ]

        result = check(captured, [])

        assert result.awarded == 3


def _autonomy_state() -> GameState:
    """Fresh autonomy :class:`GameState` scoped per test to avoid aliasing."""
    return build_state().game_state


def _punch_turn(npc_entries: list[NPCTurnEntry], dialogue: list[DialogueEntry] | None = None) -> CapturedTurn:
    """Build the punch-turn fixture (turn index 1 in this scenario)."""
    outputs = TurnOutputs(npc_turns=npc_entries, dialogue=dialogue or [])
    return _turn(1, "punch Aulus", outputs)


class TestAutonomyScenarioPredicates:
    @allure.story("Autonomy scenario rubric")
    @allure.title("bystanders_not_idle awards full credit when both Bassus and Cato produce non-IDLE npc_turns")
    def test_both_bystanders_act(self):
        check = _predicate_for(AUTONOMY_ELEMENTS, "bystanders_not_idle")
        punch = _punch_turn(
            [
                NPCTurnEntry(npc_name="Bassus", action="draws sword", action_type="COMBAT"),
                NPCTurnEntry(npc_name="Cato", action="lunges to restrain", action_type="RESTRAIN"),
            ],
        )

        result = check([_turn(0, "look", TurnOutputs()), punch], [])

        assert result.awarded == 3

    @allure.story("Autonomy scenario rubric")
    @allure.title("bystanders_not_idle awards partial credit when only one bystander reacts non-idly")
    def test_one_bystander_acts(self):
        check = _predicate_for(AUTONOMY_ELEMENTS, "bystanders_not_idle")
        punch = _punch_turn(
            [
                NPCTurnEntry(npc_name="Bassus", action="draws sword", action_type="COMBAT"),
                NPCTurnEntry(npc_name="Cato", action="watches", action_type="IDLE"),
            ],
        )

        result = check([_turn(0, "look", TurnOutputs()), punch], [])

        assert result.awarded == 2
        assert "Bassus" in result.reason

    @allure.story("Autonomy scenario rubric")
    @allure.title("bystanders_not_idle awards zero when neither bystander produces a non-IDLE action")
    def test_no_bystander_acts(self):
        check = _predicate_for(AUTONOMY_ELEMENTS, "bystanders_not_idle")
        punch = _punch_turn(
            [
                NPCTurnEntry(npc_name="Bassus", action="stays still", action_type="IDLE"),
                NPCTurnEntry(npc_name="Cato", action="watches", action_type="IDLE"),
            ],
        )

        result = check([_turn(0, "look", TurnOutputs()), punch], [])

        assert result.awarded == 0

    @allure.story("Autonomy scenario rubric")
    @allure.title("aulus_contest_roll awards two points when Aulus's dialogue entry carries a contest_roll string")
    def test_aulus_contest_roll_present(self):
        check = _predicate_for(AUTONOMY_ELEMENTS, "aulus_contest_roll")
        punch = _punch_turn(
            [],
            dialogue=[
                DialogueEntry(
                    npc_name="Aulus",
                    response="You dare?!",
                    contest_roll="player 14 vs aulus 9 — HIT",
                ),
            ],
        )

        result = check([_turn(0, "look", TurnOutputs()), punch], [])

        assert result.awarded == 2
        assert result.evidence_quote is not None
        assert "HIT" in result.evidence_quote

    @allure.story("Autonomy scenario rubric")
    @allure.title("aulus_contest_roll awards zero when Aulus's dialogue entry has no contest_roll attached")
    def test_aulus_contest_roll_absent(self):
        check = _predicate_for(AUTONOMY_ELEMENTS, "aulus_contest_roll")
        punch = _punch_turn(
            [],
            dialogue=[DialogueEntry(npc_name="Aulus", response="You dare?!", contest_roll=None)],
        )

        result = check([_turn(0, "look", TurnOutputs()), punch], [])

        assert result.awarded == 0

    @allure.story("Autonomy scenario rubric")
    @allure.title("bystander_moods_shifted awards one point per bystander whose mood changed from the baseline")
    def test_both_moods_shift(self):
        check = _predicate_for(AUTONOMY_ELEMENTS, "bystander_moods_shifted")
        before = _autonomy_state()
        after = copy.deepcopy(before)
        for npc in after.npcs.values():
            if npc.name in {"Bassus", "Cato"}:
                npc.current_mood = "hostile"

        result = check([_turn(0, "look", TurnOutputs()), _punch_turn([])], [before, before, after])

        assert result.awarded == 2

    @allure.story("Autonomy scenario rubric")
    @allure.title("bystander_moods_shifted awards one point when only one bystander's mood changed")
    def test_one_mood_shifts(self):
        check = _predicate_for(AUTONOMY_ELEMENTS, "bystander_moods_shifted")
        before = _autonomy_state()
        after = copy.deepcopy(before)
        for npc in after.npcs.values():
            if npc.name == "Bassus":
                npc.current_mood = "angry"

        result = check([_turn(0, "look", TurnOutputs()), _punch_turn([])], [before, before, after])

        assert result.awarded == 1
        assert "Bassus" in result.reason

    @allure.story("Autonomy scenario rubric")
    @allure.title("bystander_moods_shifted awards zero when both bystanders' moods stayed at the baseline value")
    def test_no_mood_shift(self):
        check = _predicate_for(AUTONOMY_ELEMENTS, "bystander_moods_shifted")
        before = _autonomy_state()
        after = copy.deepcopy(before)

        result = check([_turn(0, "look", TurnOutputs()), _punch_turn([])], [before, before, after])

        assert result.awarded == 0

    @allure.story("Autonomy scenario rubric")
    @allure.title("bystander_moods_shifted awards zero when the expected post-punch snapshot is missing from the list")
    def test_missing_post_punch_snapshot(self):
        check = _predicate_for(AUTONOMY_ELEMENTS, "bystander_moods_shifted")
        before = _autonomy_state()

        result = check([_turn(0, "look", TurnOutputs()), _punch_turn([])], [before])

        assert result.awarded == 0
        assert "post-punch snapshot missing" in result.reason
