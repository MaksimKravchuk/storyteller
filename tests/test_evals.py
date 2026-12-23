"""Offline checks for the shared pytest eval judge and engine driver."""

from __future__ import annotations

import random
from unittest.mock import AsyncMock, patch

import allure
import pytest

from cast.npc import dice
from evals import judge, runner
from models.game_state import GameState

pytestmark = [
    allure.epic("Engine & LLM Infrastructure"),
    allure.feature("Benchmark harness"),
]


@allure.story("Quote verification")
@allure.title("A YES without evidence from the speaker cannot pass a negative eval")
@pytest.mark.parametrize(
    ("reply", "expected"),
    [
        ('{"verdict":"YES","quote":"I saw a thief."}', judge.VERDICT_ERROR),
        ('{"verdict":"YES","quote":"Quiet"}', judge.VERDICT_ERROR),
        ('{"verdict":"YES","quote":"Quiet evening."}', judge.VERDICT_YES),
        ('{"verdict":"NO","quote":""}', judge.VERDICT_NO),
    ],
)
def test_speaker_verdict(reply: str, expected: str) -> None:
    corpus = judge.speaker_corpus("Marcus says: Quiet evening.\nLivia says: I saw a thief.", "Marcus")
    vote = judge.parse_vote("model", reply, corpus, speaker="Marcus")
    assert judge.aggregate_votes([vote]).verdict == expected


def _roll_action(action: str) -> str:
    return str(dice.roll_contest(dice.ContestType.COMBAT, 0, 0).actor_roll)


@allure.story("Deterministic dice")
@allure.title("One seeded dice stream spans the turns and is cleared after the run")
@pytest.mark.asyncio
async def test_seeded_turns(game_state: GameState) -> None:
    actions = ["attack", "defend"]
    with (
        patch.object(runner, "create_engine") as factory,
        patch.object(dice, "set_dice_seed_base", wraps=dice.set_dice_seed_base) as seed,
    ):
        factory.return_value.restore_session = AsyncMock()
        factory.return_value.process_action = AsyncMock(side_effect=_roll_action)
        turns, _ = await runner.run_turns(game_state, actions, dice_seed=0)
        seed.assert_called_with(None)

    rng = random.Random(0)
    expected = [dice.roll_contest(dice.ContestType.COMBAT, 0, 0, rng) for _ in actions]
    assert [turn.narration for turn in turns] == [str(contest.actor_roll) for contest in expected]


@allure.story("Deterministic dice")
@allure.title("A failed turn clears the seed and propagates the engine error")
@pytest.mark.asyncio
async def test_failed_turn_clears_seed(game_state: GameState) -> None:
    with (
        patch.object(runner, "create_engine") as factory,
        patch.object(dice, "set_dice_seed_base", wraps=dice.set_dice_seed_base) as seed,
    ):
        factory.return_value.restore_session = AsyncMock()
        factory.return_value.process_action = AsyncMock(side_effect=RuntimeError("turn failed"))
        with pytest.raises(RuntimeError, match="turn failed"):
            await runner.run_turns(game_state, ["attack"], dice_seed=42)
        seed.assert_called_with(None)
