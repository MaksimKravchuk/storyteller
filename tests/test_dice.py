"""Tests for combat dice mechanics."""

from __future__ import annotations

import contextvars
import random
from collections.abc import Iterator

import allure
import pytest

from cast.dice import (
    AGGRESSION_THRESHOLDS,
    ContestOutcome,
    ContestRoll,
    ContestType,
    roll_aggression,
    roll_contest,
    seed_task_dice,
    set_dice_seed_base,
)

_HOSTILE = "hostile"
_D20 = 20

_NPC_SKILL_HIGH = 10
_NPC_SKILL_MID = 5
_NPC_SKILL_LOW = 2
_NPC_SKILL_ZERO = 0
_NPC_SKILL_SEVEN = 7

_ROLL_THREE = 3
_ROLL_FIVE = 5
_ROLL_SEVEN = 7
_ROLL_EIGHT = 8
_ROLL_TEN = 10
_ROLL_TWELVE = 12
_ROLL_THIRTEEN = 13
_ROLL_FOURTEEN = 14
_ROLL_FIFTEEN = 15
_ROLL_SIXTEEN = 16
_ROLL_EIGHTEEN = 18

_FUZZ_SEED = 12345
_FUZZ_ITERATIONS = 200

# random.Random(31)'s first randint(1, 20) yields 1 — used to prove the
# aggression d20 lower bound is 1 (not 2).
_SEED_ROLL_ONE_FIRST = 31

_ATTACK_RATE_LOW = 700
_ATTACK_RATE_HIGH = 900

_HOSTILE_THRESHOLD = 5
_ENRAGED_THRESHOLD = 3


class _FakeRng:
    """Fake RNG for deterministic dice tests.

    When given both *npc* and *player*, yields player first then npc.
    When given only *fixed*, always returns that value.
    """

    def __init__(
        self,
        *,
        npc: int | None = None,
        player: int | None = None,
        fixed: int | None = None,
    ) -> None:
        if fixed is None:
            rolls: list[int] = [player or 0, npc or 0]
        else:
            rolls = [fixed, fixed]
        self._calls: Iterator[int] = iter(rolls)

    def randint(self, low: int, high: int) -> int:
        return next(self._calls)


def _rng(
    *,
    npc: int | None = None,
    player: int | None = None,
    fixed: int | None = None,
) -> random.Random:
    """Build a ``_FakeRng`` cast to ``random.Random``."""
    return _FakeRng(npc=npc, player=player, fixed=fixed)  # type: ignore[return-value]


@allure.epic("Combat & Action Resolution")
@allure.feature("Combat dice")
class TestCombatOutcomeCategories:
    """Tests for basic combat outcome classification."""

    @allure.story("Outcome categories")
    @allure.title("NPC with +10 skill rolling 18 vs player 5 is classified as NPC_OVERPOWERS")
    def test_npc_overpowers(self):
        combat_roll = roll_contest(
            ContestType.COMBAT, 0, _NPC_SKILL_HIGH, _rng=_rng(npc=_ROLL_EIGHTEEN, player=_ROLL_FIVE)
        )
        assert combat_roll.outcome == ContestOutcome.TARGET_DOMINATES

    @allure.story("Outcome categories")
    @allure.title("NPC holding a small edge over the player is classified as NPC_DEFENDS")
    def test_npc_defends(self):
        combat_roll = roll_contest(
            ContestType.COMBAT, 0, _NPC_SKILL_MID, _rng=_rng(npc=_ROLL_TEN, player=_ROLL_FOURTEEN)
        )
        assert combat_roll.outcome == ContestOutcome.TARGET_RESISTS

    @allure.story("Outcome categories")
    @allure.title("Player winning by a modest margin is classified as PLAYER_SUCCEEDS")
    def test_player_succeeds(self):
        combat_roll = roll_contest(
            ContestType.COMBAT, 0, _NPC_SKILL_LOW, _rng=_rng(npc=_ROLL_EIGHT, player=_ROLL_THIRTEEN)
        )
        assert combat_roll.outcome == ContestOutcome.ACTOR_SUCCEEDS

    @allure.story("Outcome categories")
    @allure.title("Player winning by a large margin against an unskilled NPC is PLAYER_DOMINATES")
    def test_player_dominates(self):
        combat_roll = roll_contest(
            ContestType.COMBAT, 0, _NPC_SKILL_ZERO, _rng=_rng(npc=_ROLL_THREE, player=_ROLL_FIFTEEN)
        )
        assert combat_roll.outcome == ContestOutcome.ACTOR_DOMINATES

    @allure.story("Outcome categories")
    @allure.title("Every combat outcome category has a human-readable description attached")
    def test_description_not_empty(self):
        for outcome in ContestOutcome:
            roll = ContestRoll(ContestType.COMBAT, outcome, _ROLL_TEN, _ROLL_TEN, 0, 0)
            assert len(roll.description) > 0

    @allure.story("Outcome categories")
    @allure.title("An unskilled NPC tying the player's roll falls back to NPC_DEFENDS with zero bonus")
    def test_zero_skill_no_bonus(self):
        combat_roll = roll_contest(ContestType.COMBAT, 0, _NPC_SKILL_ZERO, _rng=_rng(npc=_ROLL_TEN, player=_ROLL_TEN))
        assert combat_roll.target_bonus == 0
        assert combat_roll.outcome == ContestOutcome.TARGET_RESISTS


@allure.epic("Combat & Action Resolution")
@allure.feature("Combat dice")
class TestCombatBoundariesAndStats:
    """Tests for boundary conditions, recorded values, and statistical properties."""

    @allure.story("Boundary conditions")
    @allure.title("Combat outcome at exactly the NPC_DEFENDS / PLAYER_SUCCEEDS boundary resolves to NPC_DEFENDS")
    def test_boundary_npc_defends_at_zero(self):
        combat_roll = roll_contest(
            ContestType.COMBAT, 0, _NPC_SKILL_MID, _rng=_rng(npc=_ROLL_TEN, player=_ROLL_FIFTEEN)
        )
        assert combat_roll.outcome == ContestOutcome.TARGET_RESISTS

    @allure.story("Boundary conditions")
    @allure.title("One point past the NPC_DEFENDS boundary flips the outcome to PLAYER_SUCCEEDS")
    def test_boundary_player_succeeds_at_minus_one(self):
        combat_roll = roll_contest(
            ContestType.COMBAT, 0, _NPC_SKILL_MID, _rng=_rng(npc=_ROLL_TEN, player=_ROLL_SIXTEEN)
        )
        assert combat_roll.outcome == ContestOutcome.ACTOR_SUCCEEDS

    @allure.story("Boundary conditions")
    @allure.title("NPC winning by exactly five with skill bonus is classified as NPC_OVERPOWERS")
    def test_boundary_npc_overpowers_at_five(self):
        combat_roll = roll_contest(ContestType.COMBAT, 0, _NPC_SKILL_MID, _rng=_rng(npc=_ROLL_TEN, player=_ROLL_TEN))
        assert combat_roll.outcome == ContestOutcome.TARGET_DOMINATES

    @allure.story("Boundary conditions")
    @allure.title("Player winning by six or more against an unskilled NPC is classified as PLAYER_DOMINATES")
    def test_boundary_player_dominates_at_minus_six(self):
        combat_roll = roll_contest(
            ContestType.COMBAT, 0, _NPC_SKILL_ZERO, _rng=_rng(npc=_ROLL_SEVEN, player=_ROLL_THIRTEEN)
        )
        assert combat_roll.outcome == ContestOutcome.ACTOR_DOMINATES

    @allure.story("Recorded values")
    @allure.title("CombatRoll records the raw NPC roll, player roll, and skill bonus on the result object")
    def test_roll_values_recorded(self):
        combat_roll = roll_contest(
            ContestType.COMBAT, 0, _NPC_SKILL_SEVEN, _rng=_rng(npc=_ROLL_TWELVE, player=_ROLL_EIGHT)
        )
        assert combat_roll.target_roll == _ROLL_TWELVE
        assert combat_roll.actor_roll == _ROLL_EIGHT
        assert combat_roll.target_bonus == _NPC_SKILL_SEVEN

    @allure.story("Statistical properties")
    @allure.title("All d20 dice rolls fall within the valid 1..20 range across many samples")
    def test_rolls_in_valid_range(self):
        rng = random.Random(_FUZZ_SEED)
        for _ in range(_FUZZ_ITERATIONS):
            combat_roll = roll_contest(ContestType.COMBAT, 0, _NPC_SKILL_MID, _rng=rng)
            assert 1 <= combat_roll.actor_roll <= _D20
            assert 1 <= combat_roll.target_roll <= _D20

    @allure.story("Statistical properties")
    @allure.title("Combat rolls produce at least three distinct outcomes across 100 random seeds")
    def test_different_seeds_give_multiple_outcomes(self):
        outcomes = set()
        for seed in range(100):
            outcomes.add(roll_contest(ContestType.COMBAT, 0, _NPC_SKILL_MID, _rng=random.Random(seed)).outcome)
        assert len(outcomes) >= 3


@allure.epic("Combat & Action Resolution")
@allure.feature("Combat dice")
class TestAggressionRollBasic:
    """Tests for basic aggression roll mechanics."""

    @allure.story("Aggression roll")
    @allure.title("Hostile NPC rolls at or under the threshold and is flagged as will_attack")
    def test_hostile_low_threshold(self):
        agg = roll_aggression(_HOSTILE, _rng=_rng(fixed=_ROLL_FIVE))
        assert agg is not None
        assert agg.will_attack is True
        assert agg.threshold == _HOSTILE_THRESHOLD

    @allure.story("Aggression roll")
    @allure.title("Hostile NPC rolling just above the threshold declines to attack")
    def test_hostile_below_threshold(self):
        agg = roll_aggression(_HOSTILE, _rng=_rng(fixed=4))
        assert agg is not None
        assert agg.will_attack is False

    @allure.story("Aggression roll")
    @allure.title("Enraged mood uses a lower aggression threshold than hostile")
    def test_enraged_threshold(self):
        agg = roll_aggression("enraged", _rng=_rng(fixed=_ROLL_THREE))
        assert agg is not None
        assert agg.will_attack is True
        assert agg.threshold == _ENRAGED_THRESHOLD

    @allure.story("Aggression roll")
    @allure.title("Angry mood will attack when the d20 roll lands at or under the angry threshold")
    def test_angry_threshold(self):
        agg = roll_aggression("angry", _rng=_rng(fixed=_ROLL_EIGHT))
        assert agg is not None
        assert agg.will_attack is True

    @allure.story("Aggression roll")
    @allure.title("Angry mood rolling above the threshold holds back from attacking")
    def test_angry_below_threshold(self):
        agg = roll_aggression("angry", _rng=_rng(fixed=_ROLL_SEVEN))
        assert agg is not None
        assert agg.will_attack is False

    @allure.story("Aggression roll")
    @allure.title("Peaceful moods (neutral, calm, happy) do not trigger an aggression roll at all")
    def test_peaceful_mood_returns_none(self):
        assert roll_aggression("neutral") is None
        assert roll_aggression("calm") is None
        assert roll_aggression("happy") is None

    @allure.story("Aggression roll")
    @allure.title("Mood matching for aggression rolls is case-insensitive")
    def test_case_insensitive(self):
        agg = roll_aggression("HOSTILE", _rng=_rng(fixed=_ROLL_FIVE))
        assert agg is not None
        assert agg.will_attack is True


@allure.epic("Combat & Action Resolution")
@allure.feature("Combat dice")
class TestAggressionRollProperties:
    """Tests for aggression roll thresholds and statistical properties."""

    @allure.story("Aggression thresholds")
    @allure.title("Every mood in the AGGRESSION_THRESHOLDS table has a threshold in the valid 1..20 range")
    def test_all_thresholds_valid(self):
        for mood, threshold in AGGRESSION_THRESHOLDS.items():
            assert 1 <= threshold <= _D20, f"{mood} has invalid threshold {threshold}"

    @allure.story("Aggression thresholds")
    @allure.title("Across 1000 random rolls a hostile NPC attacks between 70% and 90% of the time")
    def test_hostile_high_attack_rate(self):
        rngs = [random.Random(seed) for seed in range(1000)]
        rolls = [roll_aggression(_HOSTILE, _rng=rng) for rng in rngs]
        attacks = sum(1 for roll in rolls if roll.will_attack)
        assert _ATTACK_RATE_LOW < attacks < _ATTACK_RATE_HIGH

    @allure.story("Aggression thresholds")
    @allure.title("AggressionRoll records the raw roll, the mood, and the threshold used for classification")
    def test_aggression_roll_fields(self):
        agg = roll_aggression(_HOSTILE, _rng=_rng(fixed=_ROLL_TWELVE))
        assert agg.roll == _ROLL_TWELVE
        assert agg.mood == _HOSTILE
        assert agg.threshold == _HOSTILE_THRESHOLD

    @allure.story("Aggression thresholds")
    @allure.title("Aggression d20 rolls the full 1..20 range — a seeded roll of exactly 1 is reachable")
    def test_aggression_can_roll_one(self):
        # Seed 31's first randint(1, 20) is 1: proves the lower bound is 1, not 2.
        agg = roll_aggression(_HOSTILE, _rng=random.Random(_SEED_ROLL_ONE_FIRST))
        assert agg is not None
        assert agg.roll == 1


@pytest.fixture(autouse=True)
def _reset_dice_seed() -> Iterator[None]:
    """Ensure the seed base never leaks between tests."""
    yield
    set_dice_seed_base(None)


def _roll_outcomes(count: int) -> list[tuple[int, int]]:
    rolls = [roll_contest(ContestType.COMBAT, 3, 3) for _ in range(count)]
    return [(roll.actor_roll, roll.target_roll) for roll in rolls]


def _seed_and_roll(key: str) -> tuple[int, int]:
    """Seed this (copied) context for ``key`` and return one contest's d20s."""
    seed_task_dice(key)
    roll = roll_contest(ContestType.COMBAT, 0, 0)
    return roll.actor_roll, roll.target_roll


def _roll_in_fresh_context(key: str) -> tuple[int, int]:
    """Run :func:`_seed_and_roll` in an isolated copied context (mimics a task)."""
    return contextvars.copy_context().run(_seed_and_roll, key)


@allure.epic("Benchmark determinism")
@allure.feature("Deterministic dice seam")
class TestDiceSeedBase:
    """``set_dice_seed_base`` makes dice reproducible; production stays unseeded."""

    @allure.story("Reproducibility")
    @allure.title("Re-installing the same base reproduces the exact roll sequence")
    def test_same_base_reproduces_rolls(self) -> None:
        set_dice_seed_base(20260622)
        first = _roll_outcomes(8)
        set_dice_seed_base(20260622)
        second = _roll_outcomes(8)

        assert first == second

    @allure.story("Reproducibility")
    @allure.title("Different bases yield different roll sequences")
    def test_different_bases_diverge(self) -> None:
        set_dice_seed_base(1)
        first = _roll_outcomes(12)
        set_dice_seed_base(2)
        second = _roll_outcomes(12)

        assert first != second

    @allure.story("Production fallback")
    @allure.title("With no base installed, rolls fall back to a fresh per-call RNG")
    def test_unseeded_fallback_in_range(self) -> None:
        set_dice_seed_base(None)
        roll = roll_contest(ContestType.COMBAT, 3, 3)

        assert 1 <= roll.actor_roll <= 20
        assert 1 <= roll.target_roll <= 20


@allure.epic("Benchmark determinism")
@allure.feature("Deterministic dice seam")
class TestPerTaskSeeding:
    """``seed_task_dice`` keeps concurrent (context-copied) rolls order-independent."""

    @allure.story("Order independence")
    @allure.title("Two isolated contexts seeded by the same key roll identically regardless of order")
    def test_same_key_same_roll_across_contexts(self) -> None:
        set_dice_seed_base(42)

        # Same key in two separate copied contexts → identical rolls, proving the
        # outcome does not depend on which "task" ran first.
        assert _roll_in_fresh_context("npc-A") == _roll_in_fresh_context("npc-A")

    @allure.story("Order independence")
    @allure.title("Different per-task keys produce independent rolls (no degeneracy)")
    def test_distinct_keys_roll_independently(self) -> None:
        set_dice_seed_base(42)
        seed_task_dice("npc-A")
        first = roll_contest(ContestType.COMBAT, 0, 0)
        seed_task_dice("npc-B")
        second = roll_contest(ContestType.COMBAT, 0, 0)

        assert (first.actor_roll, first.target_roll) != (second.actor_roll, second.target_roll)

    @allure.story("Production fallback")
    @allure.title("seed_task_dice is a no-op when no base is installed")
    def test_seed_task_dice_noop_unseeded(self) -> None:
        set_dice_seed_base(None)
        seed_task_dice("npc-A")  # must not raise or seed anything
        roll = roll_contest(ContestType.COMBAT, 0, 0)

        assert 1 <= roll.actor_roll <= 20
