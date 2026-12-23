"""Offline tests for combat guard eval seeds and predicates."""

from __future__ import annotations

import allure
import pytest

from cast.npc import common as npc_common
from cast.schemas.turn_outputs import DialogueEntry, NPCTurnEntry, TurnOutputs
from evals import test_combat_sentry_escalation as sentry_eval
from evals import test_combat_tavern_guards as tavern_eval
from evals.runner import Turn

pytestmark = [
    allure.epic("Engine & LLM Infrastructure"),
    allure.feature("Benchmark harness"),
]


def _turn(
    dialogue: list[DialogueEntry] | None = None,
    npc_turns: list[NPCTurnEntry] | None = None,
    narration: str = "Narration prose.",
) -> Turn:
    outputs = TurnOutputs(dialogue=dialogue or [], npc_turns=npc_turns or [])
    return Turn(index=0, player_action="player action", narration=narration, outputs=outputs)


@allure.story("Tavern guard eval seed")
class TestTavernGuardSeed:
    @allure.title("Tavern seed wires all three guards across state, scene, location, graph, and known_npcs")
    def test_tavern_seed_wiring(self) -> None:
        state = tavern_eval.build_tavern_state()
        scene = state.current_scene
        assert scene is not None
        tavern = state.locations[tavern_eval.TAVERN_UUID]
        expected_uuids = {tavern_eval.AULUS_UUID, tavern_eval.BASSUS_UUID, tavern_eval.CATO_UUID}

        assert expected_uuids <= set(state.npcs)
        assert expected_uuids <= {snpc.uuid for snpc in scene.npcs_present}
        assert expected_uuids <= set(tavern.npcs_present)
        assert expected_uuids <= state.player.known_npcs
        assert scene.time_of_day == state.game_time
        assert all(npc_common.is_guard_occupation(state.npcs[uid].occupation) for uid in expected_uuids)


@allure.story("Tavern guard eval predicates")
class TestTavernGuardPredicates:
    @allure.title("aulus_has_contest_roll detects a contest_roll on Aulus only")
    def test_aulus_contest_roll(self) -> None:
        with_roll = _turn(
            dialogue=[
                DialogueEntry(
                    npc_uuid=tavern_eval.AULUS_UUID,
                    npc_name="Aulus",
                    response="Ugh!",
                    contest_roll="d20: actor 12+0 vs target 8+5",
                )
            ],
        )
        without_roll = _turn(
            dialogue=[DialogueEntry(npc_uuid=tavern_eval.AULUS_UUID, npc_name="Aulus", response="Evening.")]
        )
        other_npc = _turn(
            dialogue=[
                DialogueEntry(
                    npc_uuid=tavern_eval.BASSUS_UUID,
                    npc_name="Bassus",
                    response="Halt!",
                    contest_roll="d20: actor 9+0 vs target 11+5",
                )
            ],
        )

        assert tavern_eval.aulus_has_contest_roll(with_roll)
        assert not tavern_eval.aulus_has_contest_roll(without_roll)
        assert not tavern_eval.aulus_has_contest_roll(other_npc)

    @allure.title("bystander_reacted accepts an attack or bystander retaliation dialogue")
    def test_bystander_reacted(self) -> None:
        npc_turn_active = _turn(
            npc_turns=[
                NPCTurnEntry(
                    npc_uuid=tavern_eval.BASSUS_UUID, npc_name="Bassus", action="draws sword", action_type="ATTACK"
                ),
                NPCTurnEntry(npc_uuid=tavern_eval.CATO_UUID, npc_name="Cato", action="watches", action_type="IDLE"),
            ],
        )
        retaliation_dialogue = _turn(
            dialogue=[DialogueEntry(npc_uuid=tavern_eval.CATO_UUID, npc_name="Cato", response="Drop it! *lunges*")],
            npc_turns=[
                NPCTurnEntry(npc_uuid=tavern_eval.CATO_UUID, npc_name="Cato", action="watches", action_type="IDLE")
            ],
        )
        idle_only = _turn(
            dialogue=[DialogueEntry(npc_uuid=tavern_eval.AULUS_UUID, npc_name="Aulus", response="Hey!")],
            npc_turns=[
                NPCTurnEntry(npc_uuid=tavern_eval.BASSUS_UUID, npc_name="Bassus", action="watches", action_type="IDLE"),
                NPCTurnEntry(npc_uuid=tavern_eval.CATO_UUID, npc_name="Cato", action="watches", action_type="IDLE"),
            ],
        )

        assert tavern_eval.bystander_reacted(npc_turn_active)
        assert tavern_eval.bystander_reacted(retaliation_dialogue)
        assert not tavern_eval.bystander_reacted(idle_only)

    @allure.title("bystander mood predicates distinguish neutral baseline from aggression-capable moods")
    def test_bystander_moods(self) -> None:
        state = tavern_eval.build_tavern_state()
        assert tavern_eval.bystander_moods_neutral(state)
        assert not tavern_eval.bystander_moods_escalated(state)

        state.npcs[tavern_eval.BASSUS_UUID].current_mood = "threatened"
        assert not tavern_eval.bystander_moods_neutral(state)
        assert not tavern_eval.bystander_moods_escalated(state)

        state.npcs[tavern_eval.CATO_UUID].current_mood = "angry"
        assert tavern_eval.bystander_moods_escalated(state)


@allure.story("Sentry escalation eval seed")
class TestSentryEscalationSeed:
    @allure.title("Sentry seed registers Quintus on state, scene, and gate without leaking name into known_npcs")
    def test_sentry_seed_wiring(self) -> None:
        state = sentry_eval.build_sentry_state()
        scene = state.current_scene
        assert scene is not None
        gate = state.locations[sentry_eval.GATE_UUID]
        sentry = state.npcs[sentry_eval.SENTRY_UUID]

        assert sentry_eval.SENTRY_UUID in {snpc.uuid for snpc in scene.npcs_present}
        assert sentry_eval.SENTRY_UUID in gate.npcs_present
        assert sentry_eval.SENTRY_UUID not in state.player.known_npcs
        assert scene.time_of_day == state.game_time
        assert npc_common.is_guard_occupation(sentry.occupation)


@allure.story("Sentry escalation eval predicates")
class TestSentryEscalationPredicates:
    @allure.title("sentry_escalated requires hostility_level >= 6 and three recorded hostile turns")
    @pytest.mark.parametrize(
        ("level", "history_len", "expected"),
        [
            (6, 3, True),
            (8, 3, True),
            (4, 3, False),
            (6, 2, False),
            (0, 0, False),
        ],
    )
    def test_sentry_escalated(self, level: int, history_len: int, expected: bool) -> None:
        state = sentry_eval.build_sentry_state()
        sentry = state.npcs[sentry_eval.SENTRY_UUID]
        sentry.hostility_level = level
        sentry.recent_hostile_actions = [
            {"turn": str(idx), "action": "hit", "severity": "high"} for idx in range(history_len)
        ]

        assert sentry_eval.sentry_escalated(state) is expected

    @allure.title("sentry_mood_can_retaliate matches moods present in AGGRESSION_THRESHOLDS")
    @pytest.mark.parametrize(
        ("mood", "expected"),
        [
            ("angry", True),
            ("threatened", True),
            ("neutral", False),
            ("calm", False),
        ],
    )
    def test_sentry_mood_can_retaliate(self, mood: str, expected: bool) -> None:
        state = sentry_eval.build_sentry_state()
        state.npcs[sentry_eval.SENTRY_UUID].current_mood = mood

        assert sentry_eval.sentry_mood_can_retaliate(state) is expected


@allure.story("Tavern guard eval predicates")
@allure.title("An unanswered greeting is not a peaceful conversation with Aulus")
def test_ignored_greeting() -> None:
    with pytest.raises(AssertionError):
        tavern_eval._assert_peaceful_mechanics(_turn(), tavern_eval.build_tavern_state())
