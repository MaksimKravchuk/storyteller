"""Tests for combat dice mechanics and the generic contest dice system."""

from __future__ import annotations

import contextvars
import random
from collections.abc import Iterator

import allure
import pytest

from cast import dice as dice_mod

AGGRESSION_THRESHOLDS = dice_mod.AGGRESSION_THRESHOLDS
CONTEST_SKILL_MAP = dice_mod.CONTEST_SKILL_MAP
ContestOutcome = dice_mod.ContestOutcome
ContestRoll = dice_mod.ContestRoll
ContestType = dice_mod.ContestType
contest_roll_to_dict = dice_mod.contest_roll_to_dict
roll_aggression = dice_mod.roll_aggression
roll_contest = dice_mod.roll_contest
seed_task_dice = dice_mod.seed_task_dice
set_dice_seed_base = dice_mod.set_dice_seed_base

_HOSTILE = "hostile"
_D20 = 20
_FUZZ_SEED = 12345
_FUZZ_ITERATIONS = 200

_DOMINATES = ContestOutcome.ACTOR_DOMINATES
_SUCCEEDS = ContestOutcome.ACTOR_SUCCEEDS
_RESISTS = ContestOutcome.TARGET_RESISTS
_OVERPOWERS = ContestOutcome.TARGET_DOMINATES

_COMBAT = ContestType.COMBAT
_OUTCOME_TITLE = "Actor roll {actor_roll} vs target roll {target_roll} (+{target_skill} skill) resolves to {outcome}"
# (actor_roll, target_roll, target_skill, outcome); actor skill is always 0.
_OUTCOME_CASES = (
    pytest.param(5, 18, 10, _OVERPOWERS, id="large_target_edge_dominates"),
    pytest.param(14, 10, 5, _RESISTS, id="slim_target_edge_resists"),
    pytest.param(13, 8, 2, _SUCCEEDS, id="moderate_actor_edge_succeeds"),
    pytest.param(15, 3, 0, _DOMINATES, id="large_actor_edge_dominates"),
)
_BOUNDARY_TITLE = "Margin boundary: actor {actor_roll} vs target {target_roll} (+{target_skill}) is {outcome}"
_BOUNDARY_CASES = (
    pytest.param(15, 10, 5, _RESISTS, id="resists_at_zero"),
    pytest.param(16, 10, 5, _SUCCEEDS, id="succeeds_at_minus_one"),
    pytest.param(10, 10, 5, _OVERPOWERS, id="overpowers_at_five"),
    pytest.param(13, 7, 0, _DOMINATES, id="dominates_at_minus_six"),
)


class _FakeRng:
    """Fake RNG for deterministic dice tests.

    Yields the actor roll first, then the target roll.
    When given *fixed*, always returns that value.
    """

    def __init__(
        self,
        *,
        actor: int | None = None,
        target: int | None = None,
        fixed: int | None = None,
    ) -> None:
        if fixed is None:
            rolls: list[int] = [actor or 0, target or 0]
        else:
            rolls = [fixed, fixed]
        self._calls: Iterator[int] = iter(rolls)

    def randint(self, low: int, high: int) -> int:
        return next(self._calls)


def _rng(
    *,
    actor: int | None = None,
    target: int | None = None,
    fixed: int | None = None,
) -> random.Random:
    """Build a ``_FakeRng`` cast to ``random.Random``."""
    return _FakeRng(actor=actor, target=target, fixed=fixed)  # type: ignore[return-value]


def _contest(
    contest_type: ContestType,
    actor_roll: int,
    target_roll: int,
    *,
    actor_skill: int = 0,
    target_skill: int = 0,
) -> ContestRoll:
    """Resolve one contest with fixed d20s for the actor and the target."""
    return roll_contest(
        contest_type,
        actor_skill,
        target_skill,
        _rng=_rng(actor=actor_roll, target=target_roll),
    )


def _described(contest_type: ContestType, outcome: ContestOutcome) -> ContestRoll:
    """Build a tied-roll ``ContestRoll`` for description checks."""
    return ContestRoll(
        contest_type=contest_type,
        outcome=outcome,
        actor_roll=10,
        target_roll=10,
        actor_bonus=0,
        target_bonus=0,
    )


@pytest.fixture(autouse=True)
def _reset_dice_seed() -> Iterator[None]:
    """Ensure the seed base never leaks between tests."""
    yield
    set_dice_seed_base(None)


@allure.epic("Combat & Action Resolution")
@allure.feature("Combat dice")
@allure.story("Outcome categories")
class TestCombatOutcomeCategories:
    """Tests for basic combat outcome classification."""

    @allure.title(_OUTCOME_TITLE)
    @pytest.mark.parametrize(("actor_roll", "target_roll", "target_skill", "outcome"), _OUTCOME_CASES)
    def test_outcome_category(self, actor_roll, target_roll, target_skill, outcome):
        combat_roll = _contest(_COMBAT, actor_roll, target_roll, target_skill=target_skill)
        assert combat_roll.outcome == outcome

    @allure.title("Every combat outcome category has a human-readable description attached")
    def test_description_not_empty(self):
        for outcome in ContestOutcome:
            assert len(_described(_COMBAT, outcome).description) > 0

    @allure.title("An unskilled NPC tying the player's roll falls back to NPC_DEFENDS with zero bonus")
    def test_zero_skill_no_bonus(self):
        combat_roll = _contest(_COMBAT, 10, 10)
        assert combat_roll.target_bonus == 0
        assert combat_roll.outcome == _RESISTS


@allure.epic("Combat & Action Resolution")
@allure.feature("Combat dice")
class TestCombatBoundariesAndStats:
    """Tests for boundary conditions, recorded values, and statistical properties."""

    @allure.story("Boundary conditions")
    @allure.title(_BOUNDARY_TITLE)
    @pytest.mark.parametrize(("actor_roll", "target_roll", "target_skill", "outcome"), _BOUNDARY_CASES)
    def test_boundary(self, actor_roll, target_roll, target_skill, outcome):
        combat_roll = _contest(_COMBAT, actor_roll, target_roll, target_skill=target_skill)
        assert combat_roll.outcome == outcome

    @allure.story("Recorded values")
    @allure.title("CombatRoll records the raw NPC roll, player roll, and skill bonus on the result object")
    def test_roll_values_recorded(self):
        combat_roll = _contest(_COMBAT, 8, 12, target_skill=7)
        assert combat_roll.target_roll == 12
        assert combat_roll.actor_roll == 8
        assert combat_roll.target_bonus == 7

    @allure.story("Statistical properties")
    @allure.title("All d20 dice rolls fall within the valid 1..20 range across many samples")
    def test_rolls_in_valid_range(self):
        rng = random.Random(_FUZZ_SEED)
        for _ in range(_FUZZ_ITERATIONS):
            combat_roll = roll_contest(_COMBAT, 0, 5, _rng=rng)
            assert 1 <= combat_roll.actor_roll <= _D20
            assert 1 <= combat_roll.target_roll <= _D20

    @allure.story("Statistical properties")
    @allure.title("Combat rolls produce at least three distinct outcomes across 100 random seeds")
    def test_different_seeds_give_multiple_outcomes(self):
        outcomes = {roll_contest(_COMBAT, 0, 5, _rng=random.Random(seed)).outcome for seed in range(100)}
        assert len(outcomes) >= 3


@allure.epic("Combat & Action Resolution")
@allure.feature("Combat dice")
@allure.story("Aggression roll")
class TestAggressionRollBasic:
    """Tests for basic aggression roll mechanics."""

    @allure.title(
        "Aggression roll of {roll} for mood {mood!r} gives will_attack={will_attack} at threshold {threshold}"
    )
    @pytest.mark.parametrize(
        ("mood", "roll", "will_attack", "threshold"),
        [
            pytest.param(_HOSTILE, 5, True, 5, id="hostile_at_threshold_attacks"),
            pytest.param(_HOSTILE, 4, False, 5, id="hostile_below_threshold_declines"),
            pytest.param("enraged", 3, True, 3, id="enraged_uses_lower_threshold"),
            pytest.param("angry", 8, True, 8, id="angry_at_threshold_attacks"),
            pytest.param("angry", 7, False, 8, id="angry_below_threshold_holds_back"),
            pytest.param("HOSTILE", 5, True, 5, id="mood_matching_is_case_insensitive"),
        ],
    )
    def test_aggression_decision(self, mood, roll, will_attack, threshold):
        agg = roll_aggression(mood, _rng=_rng(fixed=roll))
        assert agg is not None
        assert agg.will_attack is will_attack
        assert agg.threshold == threshold

    @allure.title("Peaceful moods (neutral, calm, happy) do not trigger an aggression roll at all")
    def test_peaceful_mood_returns_none(self):
        assert roll_aggression("neutral") is None
        assert roll_aggression("calm") is None
        assert roll_aggression("happy") is None


@allure.epic("Combat & Action Resolution")
@allure.feature("Combat dice")
@allure.story("Aggression thresholds")
class TestAggressionRollProperties:
    """Tests for aggression roll thresholds and statistical properties."""

    @allure.title("Every mood in the AGGRESSION_THRESHOLDS table has a threshold in the valid 1..20 range")
    def test_all_thresholds_valid(self):
        for mood, threshold in AGGRESSION_THRESHOLDS.items():
            assert 1 <= threshold <= _D20, f"{mood} has invalid threshold {threshold}"

    @allure.title("Across 1000 random rolls a hostile NPC attacks between 70% and 90% of the time")
    def test_hostile_high_attack_rate(self):
        rolls = [roll_aggression(_HOSTILE, _rng=random.Random(seed)) for seed in range(1000)]
        attacks = sum(1 for roll in rolls if roll.will_attack)
        assert 700 < attacks < 900

    @allure.title("AggressionRoll records the raw roll, the mood, and the threshold used for classification")
    def test_aggression_roll_fields(self):
        agg = roll_aggression(_HOSTILE, _rng=_rng(fixed=12))
        assert agg.roll == 12
        assert agg.mood == _HOSTILE
        assert agg.threshold == 5

    @allure.title("Aggression d20 rolls the full 1..20 range — a seeded roll of exactly 1 is reachable")
    def test_aggression_can_roll_one(self):
        # Seed 31's first randint(1, 20) is 1: proves the lower bound is 1, not 2.
        agg = roll_aggression(_HOSTILE, _rng=random.Random(31))
        assert agg is not None
        assert agg.roll == 1


@allure.epic("Combat & Action Resolution")
@allure.feature("Contest dice")
@allure.story("Contest type catalogue")
class TestContestTypeEnum:
    """All expected contest types exist."""

    @allure.title("{member} is one of the supported contest types with value {value!r}")
    @pytest.mark.parametrize(
        ("member", "value"),
        [
            (ContestType.COMBAT, "combat"),
            (ContestType.PERSUASION, "persuasion"),
            (ContestType.DECEPTION, "deception"),
            (ContestType.INTIMIDATION, "intimidation"),
            (ContestType.STEALTH, "stealth"),
        ],
    )
    def test_type_value(self, member, value):
        assert member.value == value

    @allure.title("Exactly five contest types are supported (combat, persuasion, deception, intimidation, stealth)")
    def test_five_types_total(self):
        assert len(ContestType) == 5


@allure.epic("Combat & Action Resolution")
@allure.feature("Contest dice")
@allure.story("Outcome catalogue")
class TestContestOutcomeEnum:
    """All expected contest outcomes exist."""

    @allure.title("{member} is a recognized contest outcome with value {value!r}")
    @pytest.mark.parametrize(
        ("member", "value"),
        [
            (_DOMINATES, "actor_dominates"),
            (_SUCCEEDS, "actor_succeeds"),
            (_RESISTS, "target_resists"),
            (_OVERPOWERS, "target_dominates"),
        ],
    )
    def test_outcome_value(self, member, value):
        assert member.value == value

    @allure.title("Exactly four contest outcome categories are defined")
    def test_four_outcomes_total(self):
        assert len(ContestOutcome) == 4


@allure.epic("Combat & Action Resolution")
@allure.feature("Contest dice")
@allure.story("Skill routing")
class TestContestSkillMap:
    """CONTEST_SKILL_MAP maps every ContestType to (actor_attr, target_attr)."""

    @allure.title("Every contest type has an entry in the CONTEST_SKILL_MAP")
    def test_has_all_types(self):
        for ct in ContestType:
            assert ct in CONTEST_SKILL_MAP, f"Missing map entry for {ct}"

    @allure.title("{contest_type} contests route skills to {attrs}")
    @pytest.mark.parametrize(
        ("contest_type", "attrs"),
        [
            (ContestType.COMBAT, ("combat_skill", "combat_skill")),
            (ContestType.PERSUASION, ("persuasion_skill", "persuasion_skill")),
            (ContestType.DECEPTION, ("deception_skill", "deception_skill")),
            (ContestType.INTIMIDATION, ("intimidation_skill", "intimidation_skill")),
            (ContestType.STEALTH, ("stealth_skill", "perception_skill")),
        ],
    )
    def test_skill_routing(self, contest_type, attrs):
        assert CONTEST_SKILL_MAP[contest_type] == attrs


@allure.epic("Combat & Action Resolution")
@allure.feature("Contest dice")
@allure.story("Outcome classification")
class TestRollContestOutcomes:
    """Outcome classification based on diff = target_total - actor_total."""

    @allure.title(_OUTCOME_TITLE)
    @pytest.mark.parametrize(("actor_roll", "target_roll", "target_skill", "outcome"), _OUTCOME_CASES)
    def test_outcome(self, actor_roll, target_roll, target_skill, outcome):
        result = _contest(_COMBAT, actor_roll, target_roll, target_skill=target_skill)
        assert result.outcome == outcome

    @allure.title("With zero skill on both sides a tied roll defaults to TARGET_RESISTS")
    def test_zero_skill_no_bonus(self):
        result = _contest(_COMBAT, 10, 10)
        assert result.actor_bonus == 0
        assert result.target_bonus == 0
        assert result.outcome == _RESISTS


@allure.epic("Combat & Action Resolution")
@allure.feature("Contest dice")
@allure.story("Boundary conditions")
class TestRollContestBoundaries:
    """Exact boundary conditions for outcome thresholds."""

    @allure.title(_BOUNDARY_TITLE)
    @pytest.mark.parametrize(
        ("actor_roll", "target_roll", "target_skill", "outcome"),
        [
            *_BOUNDARY_CASES,
            pytest.param(15, 10, 0, _SUCCEEDS, id="succeeds_at_minus_five_not_yet_dominating"),
        ],
    )
    def test_boundary(self, actor_roll, target_roll, target_skill, outcome):
        result = _contest(_COMBAT, actor_roll, target_roll, target_skill=target_skill)
        assert result.outcome == outcome

    @allure.title("The actor's skill bonus is added to (not subtracted from) the actor total")
    def test_actor_skill_added_to_actor_total(self):
        # actor total = 10 + 5 = 15, target total = 10 + 0 = 10, diff = -5 → ACTOR_SUCCEEDS.
        # If the skill were subtracted, actor total = 5, diff = +5 → TARGET_DOMINATES.
        result = _contest(_COMBAT, 10, 10, actor_skill=5)
        assert result.outcome == _SUCCEEDS


@allure.epic("Combat & Action Resolution")
@allure.feature("Contest dice")
@allure.story("Recorded values")
class TestRollContestFields:
    """Roll values are correctly recorded."""

    @allure.title("ContestRoll records actor roll, target roll, and both skill bonuses on the result")
    def test_roll_values_recorded(self):
        result = _contest(_COMBAT, 8, 12, target_skill=7)
        assert result.actor_roll == 8
        assert result.target_roll == 12
        assert result.actor_bonus == 0
        assert result.target_bonus == 7

    @allure.title("ContestRoll carries its originating contest type on the result object")
    def test_contest_type_recorded(self):
        result = roll_contest(ContestType.PERSUASION, 0, 5, _rng=_rng(fixed=10))
        assert result.contest_type == ContestType.PERSUASION

    @allure.title("Both actor and target skill bonuses are captured on the ContestRoll result")
    def test_both_bonuses_recorded(self):
        result = roll_contest(ContestType.DECEPTION, 3, 5, _rng=_rng(fixed=10))
        assert result.actor_bonus == 3
        assert result.target_bonus == 5


@allure.epic("Combat & Action Resolution")
@allure.feature("Contest dice")
@allure.story("Narrative descriptions")
class TestContestRollDescription:
    """Each outcome has a non-empty description."""

    @allure.title("Every combination of contest type and outcome has a non-empty narrative description")
    def test_all_outcomes_have_descriptions(self):
        for outcome in ContestOutcome:
            for ct in ContestType:
                assert len(_described(ct, outcome).description) > 0

    @allure.title("Combat contest descriptions mention physical action words like blow, hit, or strike")
    def test_combat_descriptions_mention_physical(self):
        desc = _described(_COMBAT, _DOMINATES).description.lower()
        assert any(word in desc for word in ("blow", "hit", "attack", "overwhelm", "strike", "devastat"))

    @allure.title("Social contest types use the social description text, distinct from the stealth text")
    def test_social_type_uses_social_not_stealth_descriptions(self):
        persuasion_desc = _described(ContestType.PERSUASION, _DOMINATES).description
        stealth_desc = _described(ContestType.STEALTH, _DOMINATES).description
        # The social branch must NOT collapse into the stealth branch.
        assert persuasion_desc != stealth_desc
        assert "convinced" in persuasion_desc
        assert "invisible" in stealth_desc


@allure.epic("Combat & Action Resolution")
@allure.feature("Contest dice")
@allure.story("Social contest types")
class TestRollContestSocialTypes:
    """Non-combat contest types work correctly."""

    @allure.title("{contest_type} contest with actor {actor_roll} vs target {target_roll} resolves to {outcome}")
    @pytest.mark.parametrize(
        ("contest_type", "actor_roll", "target_roll", "target_skill", "outcome"),
        [
            pytest.param(ContestType.PERSUASION, 15, 10, 5, _RESISTS, id="persuasion"),
            pytest.param(ContestType.DECEPTION, 15, 3, 0, _DOMINATES, id="deception"),
            pytest.param(ContestType.INTIMIDATION, 13, 8, 2, _SUCCEEDS, id="intimidation"),
            pytest.param(ContestType.STEALTH, 5, 18, 10, _OVERPOWERS, id="stealth_vs_perception"),
        ],
    )
    def test_contest(self, contest_type, actor_roll, target_roll, target_skill, outcome):
        result = _contest(contest_type, actor_roll, target_roll, target_skill=target_skill)
        assert result.contest_type == contest_type
        assert result.outcome == outcome


@allure.epic("Combat & Action Resolution")
@allure.feature("Contest dice")
@allure.story("Statistical properties")
class TestRollContestStatistics:
    """Statistical properties of roll_contest."""

    @allure.title("Contest dice always produce rolls within the valid 1..20 range")
    def test_rolls_in_valid_range(self):
        rng = random.Random(_FUZZ_SEED)
        for _ in range(_FUZZ_ITERATIONS):
            result = roll_contest(_COMBAT, 0, 5, _rng=rng)
            assert 1 <= result.actor_roll <= _D20
            assert 1 <= result.target_roll <= _D20

    @allure.title("Contest rolls produce at least three distinct outcomes across 100 random seeds")
    def test_different_seeds_give_multiple_outcomes(self):
        outcomes = {roll_contest(_COMBAT, 0, 5, _rng=random.Random(seed)).outcome for seed in range(100)}
        assert len(outcomes) >= 3

    @allure.title("The {side} d20 spans the full 1..20 range — a seeded {side}_roll of exactly 1 is reachable")
    @pytest.mark.parametrize(
        ("side", "seed"),
        [
            # Seed 31's first randint(1, 20) is 1: proves the actor lower bound is 1, not 2.
            ("actor", 31),
            # Seed 15's second randint(1, 20) is 1: proves the target lower bound is 1, not 2.
            ("target", 15),
        ],
    )
    def test_roll_can_be_one(self, side, seed):
        result = roll_contest(_COMBAT, 0, 0, _rng=random.Random(seed))
        assert getattr(result, f"{side}_roll") == 1


@allure.epic("Combat & Action Resolution")
@allure.feature("Contest dice")
@allure.story("Serialization")
class TestContestRollToDict:
    """contest_roll_to_dict serializes every field under its exact JSON key."""

    @allure.title("contest_roll_to_dict emits the exact key set with each value placed under the right key")
    def test_serializes_every_field_under_exact_key(self):
        roll = ContestRoll(
            contest_type=ContestType.PERSUASION,
            outcome=_SUCCEEDS,
            actor_roll=8,
            target_roll=12,
            actor_bonus=2,
            target_bonus=7,
        )
        assert contest_roll_to_dict(roll) == {
            "contest_type": "persuasion",
            "outcome": "actor_succeeds",
            "actor_roll": 8,
            "target_roll": 12,
            "actor_bonus": 2,
            "target_bonus": 7,
            "description": roll.description,
        }


def _roll_outcomes(count: int) -> list[tuple[int, int]]:
    rolls = [roll_contest(_COMBAT, 3, 3) for _ in range(count)]
    return [(roll.actor_roll, roll.target_roll) for roll in rolls]


def _seed_and_roll(key: str) -> tuple[int, int]:
    """Seed this (copied) context for ``key`` and return one contest's d20s."""
    seed_task_dice(key)
    roll = roll_contest(_COMBAT, 0, 0)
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
        roll = roll_contest(_COMBAT, 3, 3)

        assert 1 <= roll.actor_roll <= _D20
        assert 1 <= roll.target_roll <= _D20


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
        first = roll_contest(_COMBAT, 0, 0)
        seed_task_dice("npc-B")
        second = roll_contest(_COMBAT, 0, 0)

        assert (first.actor_roll, first.target_roll) != (second.actor_roll, second.target_roll)

    @allure.story("Production fallback")
    @allure.title("seed_task_dice is a no-op when no base is installed")
    def test_seed_task_dice_noop_unseeded(self) -> None:
        set_dice_seed_base(None)
        seed_task_dice("npc-A")  # must not raise or seed anything
        roll = roll_contest(_COMBAT, 0, 0)

        assert 1 <= roll.actor_roll <= _D20
