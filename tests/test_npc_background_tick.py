"""Unit tests for the off-scene NPC goal ticker."""

from unittest.mock import patch

import allure
import pytest

from cast.npc.background_tick import NPCBackgroundTicker
from cast.npc.dice import ContestOutcome, set_dice_seed_base
from models.goal import Goal, GoalKind, GoalStatus, OffSceneOutcome, OffSceneOutcomeKind
from models.location import Location
from models.npc_card import NPCCard
from models.relationship import RelationshipKind
from models.scene import Scene, SceneNPC
from tests._aftermath_helpers import RecordingMemoryManager, make_actor_target_state, seed_kill_thread
from tests._cast_helpers import contest_roll, make_uuid, memory_manager_with_stub_llm

pytestmark = [allure.epic("NPC Interaction"), allure.feature("Off-scene goal pursuit")]

_FORCED_KILL_ROLL = contest_roll(ContestOutcome.ACTOR_DOMINATES, rolls=(20, 1))


def _strand_actor_alone(state, actor: NPCCard) -> Location:
    """Relocate the actor to a fresh off-scene location with no target nearby."""
    far_off = Location(name="Docks", description="", location_type="building")
    state.locations[far_off.uuid] = far_off
    actor.location_id = far_off.uuid
    far_off.add_npc(actor.uuid)
    if state.current_scene is not None:
        state.current_scene = Scene(
            location_id=state.current_scene.location_id,
            description="",
            npcs_present=[SceneNPC(role="bystander", uuid=make_uuid("player-only"))],
        )
    return far_off


def _move_actor_offscene(state, actor: NPCCard, target: NPCCard) -> Location:
    """Relocate the actor + target to a fresh off-scene location, leaving the scene empty."""
    other = Location(name="Backroom", description="", location_type="building")
    state.locations[other.uuid] = other
    actor.location_id = other.uuid
    target.location_id = other.uuid
    other.add_npc(actor.uuid)
    other.add_npc(target.uuid)
    if state.current_scene is not None:
        state.current_scene = Scene(
            location_id=state.current_scene.location_id,
            description="",
            npcs_present=[SceneNPC(role="bystander", uuid=make_uuid("player-only"))],
        )
    return other


class TestNPCBackgroundTicker:
    """``NPCBackgroundTicker`` advances goals when the player isn't watching."""

    @allure.story("Threshold gating")
    @allure.title("Tick is a no-op when the clock barely moved")
    def test_short_advance_no_op(self) -> None:
        state, actor, target, _ = make_actor_target_state()
        actor.life_goal = Goal(kind=GoalKind.KILL, description="x", target_uuid=target.uuid)
        _move_actor_offscene(state, actor, target)
        memory = RecordingMemoryManager()

        ticker = NPCBackgroundTicker(state, memory)
        ticker.tick(hours_advanced=0.5)

        assert actor.life_goal.turns_pursued == 0
        assert memory.calls == []

    @allure.story("Eligibility")
    @allure.title("Tick skips a dead goal-holder so corpses don't keep stalking off-scene")
    def test_dead_actor_skipped(self) -> None:
        state, actor, target, _ = make_actor_target_state()
        actor.life_goal = Goal(kind=GoalKind.KILL, description="x", target_uuid=target.uuid)
        _move_actor_offscene(state, actor, target)
        actor.physical_status = "dead"
        memory = RecordingMemoryManager()

        ticker = NPCBackgroundTicker(state, memory)
        ticker.tick(hours_advanced=8.0)

        assert target.physical_status == "healthy"
        assert actor.life_goal.turns_pursued == 0
        assert memory.calls == []

    @allure.story("Eligibility")
    @allure.title("Tick skips on-scene NPCs — they get their normal NPC turn instead")
    def test_on_scene_npcs_skipped(self) -> None:
        state, actor, target, _ = make_actor_target_state()
        actor.life_goal = Goal(kind=GoalKind.KILL, description="x", target_uuid=target.uuid)
        memory = RecordingMemoryManager()

        ticker = NPCBackgroundTicker(state, memory)
        ticker.tick(hours_advanced=8.0)

        assert actor.life_goal.turns_pursued == 0
        assert memory.calls == []

    @allure.story("Co-located target")
    @allure.title("Off-scene actor with co-located target rolls a contest and persists the outcome")
    def test_co_located_off_scene_pair_resolves(self) -> None:
        state, actor, target, _ = make_actor_target_state()
        actor.life_goal = Goal(kind=GoalKind.KILL, description="x", target_uuid=target.uuid)
        seed_kill_thread(state, actor, target)
        backroom = _move_actor_offscene(state, actor, target)
        memory = RecordingMemoryManager()

        ticker = NPCBackgroundTicker(state, memory)
        with patch("cast.npc.common.roll_contest", return_value=_FORCED_KILL_ROLL):
            ticker.tick(hours_advanced=8.0)

        assert target.physical_status == "dead"
        assert actor.life_goal.status is GoalStatus.COMPLETED
        assert state.world_state.threads[0].status == "resolved"
        assert len(memory.calls) == 1
        assert memory.calls[0]["location_id"] == backroom.uuid
        assert memory.calls[0]["salience"] == pytest.approx(0.85)  # salience_presets.COMBAT

    @allure.story("Lone actor")
    @allure.title("Off-scene actor without target nearby just records progress and ticks turns")
    def test_no_target_nearby_records_progress(self) -> None:
        state, actor, target, _ = make_actor_target_state()
        actor.life_goal = Goal(kind=GoalKind.KILL, description="x", target_uuid=target.uuid)
        _strand_actor_alone(state, actor)
        memory = RecordingMemoryManager()

        ticker = NPCBackgroundTicker(state, memory)
        ticker.tick(hours_advanced=8.0)

        assert actor.life_goal.turns_pursued == 1
        assert any("offscreen wait" in note for note in actor.life_goal.progress_notes)
        assert actor.life_goal.last_outcome is None  # KILL never stamps last_outcome
        assert target.physical_status == "healthy"
        assert memory.calls == []

    @allure.story("Off-scene grudge")
    @allure.title("An off-scene attack leaves a memory and only survivors form a grudge")
    @pytest.mark.parametrize(("seed", "action", "status"), [(17, "attacked", "wounded"), (5, "killed", "dead")])
    def test_off_scene_grudge_and_memory(self, seed: int, action: str, status: str) -> None:
        state, actor, target, _ = make_actor_target_state()
        actor.attributes["combat_skill"] = 6
        target.attributes["combat_skill"] = 5
        actor.life_goal = Goal(kind=GoalKind.KILL, description="kill Marcus", target_uuid=target.uuid)
        backroom = _move_actor_offscene(state, actor, target)
        baseline_ids = {node.uuid for node in state.knowledge_graph.all_nodes()}
        ticker = NPCBackgroundTicker(state, memory_manager_with_stub_llm(state.knowledge_graph))

        set_dice_seed_base(seed)
        try:
            ticker.tick(hours_advanced=8.0)
        finally:
            set_dice_seed_base(None)

        new_nodes = [node for node in state.knowledge_graph.all_nodes() if node.uuid not in baseline_ids]
        expected_slots = (actor.uuid, target.name, action, status, backroom.uuid)
        assert any(
            (node.subject_id, node.object, node.action, node.outcome, node.location_id) == expected_slots
            for node in new_nodes
        )
        assert target.physical_status == status
        if status == "dead":
            assert target.relationships == []
            assert target.life_goal is None
            assert actor.life_goal.status is GoalStatus.COMPLETED
            return
        assert target.hostility_level == 0  # ADR-0024: never touches player-directed hostility
        assert any(
            rel.target_uuid == str(actor.uuid) and rel.kind is RelationshipKind.ENEMY and rel.intensity <= -2
            for rel in target.relationships
        )
        assert target.life_goal is not None
        assert target.life_goal.kind is GoalKind.KILL
        assert target.life_goal.target_uuid == actor.uuid


class TestOffSceneNonKillResolvers:
    """PURSUE / ACQUIRE / REST resolve deterministically off-scene (no LLM, no dice)."""

    @pytest.mark.parametrize(
        ("goal_kind", "description", "expected_outcome"),
        (
            (
                GoalKind.PURSUE,
                "shadow Marcus",
                OffSceneOutcome(kind=OffSceneOutcomeKind.PURSUE_CAUGHT_UP, detail="Marcus"),
            ),
            (
                GoalKind.ACQUIRE,
                "the senator's ledger",
                OffSceneOutcome(kind=OffSceneOutcomeKind.ACQUIRE_PROGRESS, detail="the senator's ledger"),
            ),
            (
                GoalKind.REST,
                "recover from the brawl",
                OffSceneOutcome(kind=OffSceneOutcomeKind.REST_RECOVERED),
            ),
        ),
    )
    @allure.story("Eligibility")
    @allure.title("PURSUE, ACQUIRE, and REST are eligible and reach deterministic resolvers")
    def test_registered_non_kill_goal_kinds_reach_resolvers(
        self,
        goal_kind: GoalKind,
        description: str,
        expected_outcome: OffSceneOutcome,
    ) -> None:
        state, actor, target, _ = make_actor_target_state()
        actor.life_goal = Goal(kind=goal_kind, description=description, target_uuid=target.uuid)
        if goal_kind is GoalKind.PURSUE:
            _move_actor_offscene(state, actor, target)
        else:
            _strand_actor_alone(state, actor)
        if goal_kind is GoalKind.REST:
            actor.physical_status = "wounded"

        ticker = NPCBackgroundTicker(state, RecordingMemoryManager())
        with patch("cast.npc.common.roll_contest", side_effect=AssertionError("non-KILL resolver used dice")):
            ticker.tick(hours_advanced=8.0)

        assert actor.life_goal.turns_pursued == 1
        assert actor.life_goal.last_outcome == expected_outcome

    @allure.story("PURSUE")
    @allure.title("PURSUE goal-holder co-located with quarry stamps a 'caught up' outcome")
    def test_pursue_caught_up(self) -> None:
        state, actor, target, _ = make_actor_target_state()
        actor.life_goal = Goal(kind=GoalKind.PURSUE, description="shadow Marcus", target_uuid=target.uuid)
        _move_actor_offscene(state, actor, target)
        memory = RecordingMemoryManager()

        ticker = NPCBackgroundTicker(state, memory)
        ticker.tick(hours_advanced=8.0)

        assert actor.life_goal.turns_pursued == 1
        assert actor.life_goal.last_outcome == OffSceneOutcome(
            kind=OffSceneOutcomeKind.PURSUE_CAUGHT_UP, detail="Marcus"
        )
        assert target.physical_status == "healthy"  # PURSUE is non-lethal — no contest
        assert memory.calls == []

    @allure.story("PURSUE")
    @allure.title("PURSUE goal-holder with no quarry nearby stamps a 'still on the trail' outcome")
    def test_pursue_still_tracking(self) -> None:
        state, actor, target, _ = make_actor_target_state()
        actor.life_goal = Goal(kind=GoalKind.PURSUE, description="shadow Marcus", target_uuid=target.uuid)
        _strand_actor_alone(state, actor)
        memory = RecordingMemoryManager()

        ticker = NPCBackgroundTicker(state, memory)
        ticker.tick(hours_advanced=8.0)

        assert actor.life_goal.turns_pursued == 1
        assert actor.life_goal.last_outcome == OffSceneOutcome(
            kind=OffSceneOutcomeKind.PURSUE_TRACKING, detail="Marcus"
        )

    @allure.story("ACQUIRE")
    @allure.title("ACQUIRE goal accrues headway before the securing threshold")
    def test_acquire_makes_headway(self) -> None:
        state, actor, _, _ = make_actor_target_state()
        actor.life_goal = Goal(kind=GoalKind.ACQUIRE, description="the senator's ledger")
        _strand_actor_alone(state, actor)
        memory = RecordingMemoryManager()

        ticker = NPCBackgroundTicker(state, memory)
        ticker.tick(hours_advanced=8.0)

        assert actor.life_goal.status is GoalStatus.ACTIVE
        assert actor.life_goal.last_outcome == OffSceneOutcome(
            kind=OffSceneOutcomeKind.ACQUIRE_PROGRESS, detail="the senator's ledger"
        )

    @allure.story("ACQUIRE")
    @allure.title("ACQUIRE goal completes once it has accrued enough off-scene steps")
    def test_acquire_secures_after_threshold(self) -> None:
        state, actor, _, _ = make_actor_target_state()
        actor.life_goal = Goal(
            kind=GoalKind.ACQUIRE,
            description="the senator's ledger",
            turns_pursued=2,
        )
        _strand_actor_alone(state, actor)
        memory = RecordingMemoryManager()

        ticker = NPCBackgroundTicker(state, memory)
        ticker.tick(hours_advanced=8.0)

        assert actor.life_goal.status is GoalStatus.COMPLETED
        assert actor.life_goal.last_outcome == OffSceneOutcome(
            kind=OffSceneOutcomeKind.ACQUIRE_SECURED, detail="the senator's ledger"
        )

    @allure.story("REST")
    @allure.title("REST goal heals a recoverable status to healthy and completes")
    def test_rest_heals_and_completes(self) -> None:
        state, actor, _, _ = make_actor_target_state()
        actor.life_goal = Goal(kind=GoalKind.REST, description="recover from the brawl")
        actor.physical_status = "wounded"
        _strand_actor_alone(state, actor)
        memory = RecordingMemoryManager()

        ticker = NPCBackgroundTicker(state, memory)
        ticker.tick(hours_advanced=8.0)

        assert actor.physical_status == "healthy"
        assert actor.life_goal.status is GoalStatus.COMPLETED
        assert actor.life_goal.last_outcome == OffSceneOutcome(kind=OffSceneOutcomeKind.REST_RECOVERED)

    @allure.story("REST")
    @allure.title("Healthy REST goal-holder just logs the lull without completing")
    def test_rest_already_healthy_logs_lull(self) -> None:
        state, actor, _, _ = make_actor_target_state()
        actor.life_goal = Goal(kind=GoalKind.REST, description="take it easy")
        _strand_actor_alone(state, actor)
        memory = RecordingMemoryManager()

        ticker = NPCBackgroundTicker(state, memory)
        ticker.tick(hours_advanced=8.0)

        assert actor.physical_status == "healthy"
        assert actor.life_goal.status is GoalStatus.ACTIVE
        assert actor.life_goal.last_outcome == OffSceneOutcome(kind=OffSceneOutcomeKind.REST_AT_EASE)

    @allure.story("Cost")
    @allure.title("Background ticking does not route deterministic resolvers through an LLM client")
    def test_non_kill_background_tick_makes_no_llm_calls(self) -> None:
        state, actor, target, _ = make_actor_target_state()
        actor.life_goal = Goal(kind=GoalKind.PURSUE, description="shadow Marcus", target_uuid=target.uuid)
        target.life_goal = Goal(kind=GoalKind.ACQUIRE, description="the senator's ledger")
        _move_actor_offscene(state, actor, target)
        memory = RecordingMemoryManager()

        no_llm = AssertionError("background tick must not call an LLM")
        ticker = NPCBackgroundTicker(state, memory)
        with (
            patch("llm.factory.create_llm_client", side_effect=no_llm),
            patch("llm.openai_client.OpenAIClient.send_message", side_effect=no_llm),
            patch("llm.anthropic_client.AnthropicClient.send_message", side_effect=no_llm),
        ):
            ticker.tick(hours_advanced=8.0)

        assert actor.life_goal.last_outcome == OffSceneOutcome(
            kind=OffSceneOutcomeKind.PURSUE_CAUGHT_UP, detail="Marcus"
        )
        assert target.life_goal.last_outcome == OffSceneOutcome(
            kind=OffSceneOutcomeKind.ACQUIRE_PROGRESS, detail="the senator's ledger"
        )
        assert memory.calls == []

    @allure.story("Eligibility")
    @allure.title("A goal kind without a resolver is still skipped off-scene")
    def test_unresolved_goal_kind_skipped(self) -> None:
        state, actor, _, _ = make_actor_target_state()
        actor.life_goal = Goal(kind=GoalKind.PROTECT, description="guard the gate")
        _strand_actor_alone(state, actor)

        ticker = NPCBackgroundTicker(state, RecordingMemoryManager())
        ticker.tick(hours_advanced=8.0)

        assert actor.life_goal.turns_pursued == 0
        assert actor.life_goal.last_outcome is None

    @allure.story("Eligibility")
    @allure.title("Off-scene social life goals are intentionally inert")
    def test_social_life_goal_is_intentionally_inert_off_scene(self) -> None:
        state, actor, target, _ = make_actor_target_state()
        actor.life_goal = Goal(kind=GoalKind.BEFRIEND, description="x", target_uuid=target.uuid)
        _move_actor_offscene(state, actor, target)
        memory = RecordingMemoryManager()

        ticker = NPCBackgroundTicker(state, memory)
        ticker.tick(hours_advanced=8.0)

        assert actor.life_goal.status is GoalStatus.ACTIVE
        assert actor.life_goal.turns_pursued == 0
        assert actor.life_goal.progress_notes == []
        assert memory.calls == []

    @allure.story("PURSUE")
    @allure.title("PURSUE goal whose quarry was killed elsewhere abandons the chase")
    def test_pursue_dead_quarry_abandons(self) -> None:
        state, actor, target, _ = make_actor_target_state()
        actor.life_goal = Goal(kind=GoalKind.PURSUE, description="shadow Marcus", target_uuid=target.uuid)
        target.physical_status = "dead"
        _strand_actor_alone(state, actor)

        ticker = NPCBackgroundTicker(state, RecordingMemoryManager())
        ticker.tick(hours_advanced=8.0)

        assert actor.life_goal.status is GoalStatus.ABANDONED
        assert actor.life_goal.last_outcome == OffSceneOutcome(
            kind=OffSceneOutcomeKind.PURSUE_TARGET_DEAD, detail="Marcus"
        )

    @allure.story("REST")
    @allure.title("REST heals a free-form injury status, not just exact-match statuses")
    def test_rest_heals_free_form_status(self) -> None:
        state, actor, _, _ = make_actor_target_state()
        actor.life_goal = Goal(kind=GoalKind.REST, description="mend")
        actor.physical_status = "wounded left arm"
        _strand_actor_alone(state, actor)

        ticker = NPCBackgroundTicker(state, RecordingMemoryManager())
        ticker.tick(hours_advanced=8.0)

        assert actor.physical_status == "healthy"
        assert actor.life_goal.status is GoalStatus.COMPLETED

    @allure.story("Eligibility")
    @allure.title("An actor killed earlier in the same tick does not run its own resolver")
    def test_actor_killed_mid_tick_skips_resolver(self) -> None:
        # Brutus (KILL) and a co-located ACQUIRE holder are both off-scene
        # and eligible; Brutus's lethal contest kills the ACQUIRE holder
        # before its resolver runs, so the corpse must not "secure" anything.
        state, brutus, victim, _ = make_actor_target_state()
        brutus.life_goal = Goal(kind=GoalKind.KILL, description="kill Marcus", target_uuid=victim.uuid)
        victim.life_goal = Goal(kind=GoalKind.ACQUIRE, description="a fortune", turns_pursued=2)
        seed_kill_thread(state, brutus, victim)
        _move_actor_offscene(state, brutus, victim)

        ticker = NPCBackgroundTicker(state, RecordingMemoryManager())
        with patch("cast.npc.common.roll_contest", return_value=_FORCED_KILL_ROLL):
            ticker.tick(hours_advanced=8.0)

        assert victim.physical_status == "dead"
        # The dead victim's ACQUIRE goal never secured / completed.
        assert victim.life_goal.status is GoalStatus.ACTIVE
        assert victim.life_goal.last_outcome is None
