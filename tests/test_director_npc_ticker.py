"""PlanExecutor wiring tests: NPCTicker departures and the WorldChronicler gate.

The deterministic NPC departure step runs *after*
:meth:`PlanExecutor._resolve_npc_turns` and *before*
:meth:`PlanExecutor._advance_world_state`, so a populated
``raw_outputs.npc_departures`` list reaches both the World Chronicler
(for prompt context) and the Narrator (for the player-facing prose).

The chronicler only runs when (1) a scene was built this turn and (2) the
cast wires one. On a miss it is skipped entirely. (The matching Dramaturge
gate tests live in ``test_dramaturge.py``.)
"""

from __future__ import annotations

from functools import partial
from unittest.mock import AsyncMock

import allure
import pytest

from cast import director_execution, schemas as _cast_schemas
from models import (
    game_state as gs_mod,
    location as location_mod,
    npc_card as npc_card_mod,
    scene as scene_mod,
    world_state as world_state_mod,
)
from tests import _cast_helpers, _factories, director_helpers

chronicler_schema = _cast_schemas.chronicler_response
make_uuid = director_helpers.make_uuid
route_plan = director_helpers.route_plan
make_mock_agent = director_helpers.make_mock_agent
NPCCard = npc_card_mod.NPCCard
Scene = scene_mod.Scene
SceneNPC = scene_mod.SceneNPC

_BARTENDER_UUID = make_uuid("npc-bartender")
_GUARD_UUID = make_uuid("npc-guard")
_TAVERN = make_uuid("tavern")


def _register_npc(gs: gs_mod.GameState, npc_uuid, name: str, occupation: str, *, introduced: bool = False) -> NPCCard:
    npc = director_helpers.setup_npc(gs, npc_uuid, name=name, occupation=occupation)
    if introduced:
        gs.player.known_npcs.add(npc_uuid)
    return npc


def _register_into(gs: gs_mod.GameState, card: NPCCard) -> None:
    """Registrar used as PlanExecutor.register_npc_fn.

    A ``lambda npc: None`` registrar silently hides every freshly-generated
    NPCCard from ``gs.npcs`` — which makes ``NPCTicker._departure``
    short-circuit on every same-turn generation path and renders the
    skip_uuids feature untestable.
    """
    gs.npcs[card.uuid] = card


def _executor(game_time: str | None = None, narration: str = "Narrated.", **agents):
    """Real PlanExecutor over a fresh state; returns ``(executor, gs, narrator)``."""
    gs = _factories.make_game_state(game_time=game_time)
    narrator = make_mock_agent(narration)
    executor = _cast_helpers.build_plan_executor(
        gs,
        narrator=narrator,
        register_npc_fn=partial(_register_into, gs),
        **agents,
    )
    return executor, gs, narrator


async def _run(executor, action_type: str, player_action: str, **plan_kwargs) -> str:
    return await executor.execute_plan(
        plan=route_plan(action_type, **plan_kwargs),
        player_action=player_action,
        completed_events=[],
    )


def _seed_tavern_scene(gs: gs_mod.GameState, *npc_uuids) -> Scene:
    scene = _factories.make_scene(*npc_uuids, description="The Rusty Anchor tavern.", location_id=_TAVERN)
    gs.current_scene = scene
    return scene


def _departures(agent) -> list[str]:
    """``npc_departures`` of the ``TurnOutputs`` last handed to ``agent.execute``."""
    outputs = agent.execute.call_args.kwargs["input_data"]
    return outputs.npc_departures


@allure.epic("NPC Interaction")
@allure.feature("NPC autonomy wiring")
@allure.story("Ticker gate")
@pytest.mark.asyncio
class TestPlanExecutorTickerGate:
    @allure.title("{scenario}")
    @pytest.mark.parametrize(
        ("scenario", "introduced", "present", "absent"),
        [
            pytest.param(
                "PlanExecutor populates npc_departures with schedule-evicted NPCs on a TALK turn",
                True,
                "Marco (bartender)",
                None,
                id="introduced",
            ),
            # Consumer-seam regression: the gate must hold on the TurnOutputs the
            # Narrator actually receives, not just inside the Ticker unit. Marco is
            # registered but never introduced, so his departure surfaces as his role.
            pytest.param(
                "An unintroduced evicted NPC reaches the Narrator as a descriptor, never a proper name",
                False,
                "bartender",
                "Marco",
                id="unintroduced",
            ),
        ],
    )
    async def test_bartender_evicted_on_talk_in_morning(self, scenario, introduced, present, absent):
        executor, gs, narrator = _executor(game_time="morning")
        _register_npc(gs, _BARTENDER_UUID, "Marco", "bartender", introduced=introduced)
        scene = _seed_tavern_scene(gs, _BARTENDER_UUID)

        await _run(executor, "TALK", "look around the tavern", delegate=[], targets=[])

        assert scene.npcs_present == []
        narrator.execute.assert_awaited_once()
        departures = _departures(narrator)
        assert len(departures) == 1
        if introduced:
            assert departures[0].startswith(present)
        else:
            assert present in departures[0]
            assert absent not in departures[0]

    @allure.title("PlanExecutor skips the ticker entirely when there is no current scene")
    async def test_ticker_skipped_without_scene(self):
        executor, gs, narrator = _executor(game_time="morning")
        _register_npc(gs, _BARTENDER_UUID, "Marco", "bartender")
        # No scene set up — current_scene is None.
        assert gs.current_scene is None

        await _run(executor, "TALK", "shout into the void", delegate=[], targets=[])

        assert _departures(narrator) == []

    @allure.title("PlanExecutor leaves the scene untouched when no NPC's schedule says 'absent'")
    async def test_no_departures_when_all_present(self):
        executor, gs, narrator = _executor(game_time="morning")
        _register_npc(gs, _GUARD_UUID, "Lucia", "guard")  # day-shift, present in morning
        scene = _seed_tavern_scene(gs, _GUARD_UUID)

        await _run(executor, "TALK", "look around", delegate=[], targets=[])

        assert [snpc.uuid for snpc in scene.npcs_present] == [_GUARD_UUID]
        assert _departures(narrator) == []

    @allure.title("WorldChronicler sees npc_departures in the TurnOutputs it receives")
    async def test_chronicler_sees_departures(self):
        chronicler = make_mock_agent(chronicler_schema.ChroniclerResponse())
        executor, gs, _ = _executor(game_time="night", world_chronicler=chronicler)
        _register_npc(gs, _GUARD_UUID, "Lucia", "guard", introduced=True)
        # Force raw_outputs.scene to be set so the chronicler gate opens: the mocked
        # scene_builder returns a scene with the existing guard still in it on a MOVE
        # (one of the two action types that still trigger a scene rebuild post-KER-33).
        executor._scene_builder.execute = AsyncMock(return_value=_seed_tavern_scene(gs, _GUARD_UUID))

        await _run(executor, "MOVE", "walk to the tavern", delegate=["scene_builder"], targets=[])

        chronicler.execute.assert_awaited_once()
        departures = _departures(chronicler)
        assert len(departures) == 1
        assert "Lucia" in departures[0]


@allure.epic("NPC Interaction")
@allure.feature("NPC autonomy wiring")
@allure.story("Same-turn generation skip")
@pytest.mark.asyncio
class TestPlanExecutorSameTurnEvictionSkip:
    """Verify the ticker does not evict NPCs generated this very turn."""

    @allure.title("A bartender generated this turn is NOT evicted by a morning-tavern rebuild")
    async def test_same_turn_generated_npc_not_evicted(self):
        executor, gs, narrator = _executor(game_time="morning")
        # Scene builder returns a shell SceneNPC (no uuid); init_scene_npcs backs it
        # with the NPCCard the generator returns, matching the real runtime flow.
        scene = Scene(
            location_id=_TAVERN,
            description="The Rusty Anchor, mid-morning.",
            npcs_present=[SceneNPC(role="bartender")],
        )
        executor._scene_builder.execute = AsyncMock(return_value=scene)
        marco = NPCCard(name="Marco", occupation="bartender")
        executor._npc_generator.execute = AsyncMock(return_value=[marco])

        await _run(executor, "EXPLORE", "step into the tavern", delegate=["scene_builder"], targets=[])

        # Marco must survive — he was generated *this* turn.
        assert len(scene.npcs_present) == 1
        assert scene.npcs_present[0].uuid == marco.uuid
        assert _departures(narrator) == []
        # Sanity: the NPCCard also made it into the game state via the real
        # registrar — if this fails the fixture is broken, not the feature.
        assert gs.npcs[marco.uuid] is marco

    @allure.title("A pre-existing absent NPC is still evicted during a scene rebuild")
    async def test_scene_rebuild_still_evicts_pre_existing_absent_npc(self):
        # Regression partner to the test above: `skip_uuids` must shield *only*
        # the NPCs generated this turn. An already-registered guard standing in a
        # night tavern should still get evicted by the schedule.
        executor, gs, narrator = _executor(game_time="night")
        lucia = _register_npc(gs, _GUARD_UUID, "Lucia", "guard", introduced=True)
        assert lucia.occupation == "guard"
        # Scene rebuilds to include the existing guard plus a fresh bartender shell.
        scene = Scene(
            location_id=_TAVERN,
            description="The Rusty Anchor after dark.",
            npcs_present=[SceneNPC(role="guard", uuid=_GUARD_UUID), SceneNPC(role="bartender")],
        )
        executor._scene_builder.execute = AsyncMock(return_value=scene)
        marco = NPCCard(name="Marco", occupation="bartender")
        executor._npc_generator.execute = AsyncMock(return_value=[marco])

        await _run(executor, "EXPLORE", "walk into the tavern", delegate=["scene_builder"], targets=[])

        # Marco (new this turn) stays; Lucia (pre-existing) gets evicted.
        remaining_uuids = [snpc.uuid for snpc in scene.npcs_present]
        assert marco.uuid in remaining_uuids
        assert _GUARD_UUID not in remaining_uuids
        departures = _departures(narrator)
        assert len(departures) == 1
        assert "Lucia" in departures[0]

    @allure.title("skip_uuids unions new NPCs from both _prepare_scene and _process_target_npcs")
    async def test_union_of_new_uuids_across_both_helpers(self):
        # Regression guard for the ``|=`` union in ``execute_plan``: both
        # ``_prepare_scene`` (SceneBuilder shells) and ``_process_target_npcs``
        # (``_ensure_npc_targets_in_scene`` shells) can generate NPCs on the same
        # turn. Only this test puts both sources on one turn, so a broken union
        # would let one of the two schedule-absent NPCs slip past the skip set.
        executor, _, narrator = _executor(game_time="night")
        # SceneBuilder produces one guard shell; guards are absent at night.
        scene = Scene(
            location_id=_TAVERN, description="The Rusty Anchor at night.", npcs_present=[SceneNPC(role="guard")]
        )
        executor._scene_builder.execute = AsyncMock(return_value=scene)
        # npc_generator runs twice: _prepare_scene's init pass → [lucia], then
        # _process_target_npcs's init pass → [bruno]. Both are absent at night.
        lucia = NPCCard(name="Lucia", occupation="guard")
        bruno = NPCCard(name="Bruno", occupation="baker")
        executor._npc_generator.execute = AsyncMock(side_effect=[[lucia], [bruno]])
        # Silence the dialogue/retaliation path; the test only cares about who the ticker keeps.
        executor._dialogue.handle_dialogue = AsyncMock(return_value=([], set()))
        executor._retaliation.check_retaliation = AsyncMock(return_value=[])

        await _run(
            executor,
            "EXPLORE",
            "walk into the tavern and find the baker",
            delegate=["scene_builder", "npc_generator"],
            targets=["Bruno the baker"],
        )

        # Both must survive — a broken union would drop one of them.
        remaining_uuids = {snpc.uuid for snpc in scene.npcs_present}
        assert lucia.uuid in remaining_uuids
        assert bruno.uuid in remaining_uuids
        assert _departures(narrator) == []


def _chronicle() -> chronicler_schema.ChroniclerResponse:
    return chronicler_schema.ChroniclerResponse(
        new_threads=[
            chronicler_schema.WorldThreadDraft(description="Rumours of a senator poisoning", category="political"),
        ],
        thread_updates=[],
        scheduled_events=[
            chronicler_schema.ScheduledEventDraft(
                name="Courier arrives with news",
                hours_from_now=4.0,
                location_id=make_uuid("forum"),
                scope="remote",
                on_complete_description="A courier bursts in with sealed dispatches.",
            ),
        ],
        world_mood="tense, watchful",
    )


def _continue_in_forum(gs: gs_mod.GameState) -> None:
    """A continuation turn assumes a scene already exists; without it the
    fresh-session fallback in _prepare_scene would build one and trip the gate.
    """
    gs.current_scene = Scene(location_id=make_uuid("forum"), description="The bustling Forum.")


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("World Chronicler wiring")
@allure.story("Chronicler gate")
@pytest.mark.asyncio
class TestPlanExecutorChroniclerGate:
    @allure.title("PlanExecutor applies ChroniclerResponse when a scene was built and a chronicler is wired")
    async def test_chronicler_applied_on_new_scene(self):
        chronicler = make_mock_agent(_chronicle())
        executor, gs, _ = _executor(world_chronicler=chronicler)

        await _run(executor, "EXPLORE", "explore the forum", delegate=["scene_builder"])

        chronicler.execute.assert_awaited_once()
        thread = gs.world_state.threads[0]
        assert len(gs.world_state.threads) == 1
        assert thread.description == "Rumours of a senator poisoning"
        assert thread.introduced_scene == gs.scene_number
        assert thread.last_advanced_scene == gs.scene_number
        assert gs.world_state.world_mood == "tense, watchful"
        assert gs.world_state.last_chronicled_scene == gs.scene_number
        pending = executor._event_manager.get_pending_events()
        assert any(ev.name == "Courier arrives with news" for ev in pending)

    @allure.title("PlanExecutor filters unknown entity references from new Chronicler threads")
    async def test_chronicler_new_thread_filters_unknown_entity_refs(self):
        known_location_id = make_uuid("known-location")
        known_npc_id = make_uuid("known-npc")
        chronicler = make_mock_agent(
            chronicler_schema.ChroniclerResponse(
                new_threads=[
                    chronicler_schema.WorldThreadDraft(
                        description="Brutus presses Marcus in the taberna",
                        category="political",
                        involved_locations=[known_location_id, make_uuid("unknown-location")],
                        involved_npcs=[known_npc_id, make_uuid("unknown-npc")],
                    ),
                ],
            ),
        )
        executor, gs, _ = _executor(world_chronicler=chronicler)
        gs.locations[known_location_id] = location_mod.Location(uuid=known_location_id, name="Forum")
        gs.npcs[known_npc_id] = NPCCard(uuid=known_npc_id, name="Brutus")

        await _run(executor, "EXPLORE", "explore the forum", delegate=["scene_builder"])

        assert gs.world_state.threads[0].involved_locations == [known_location_id]
        assert gs.world_state.threads[0].involved_npcs == [known_npc_id]

    @allure.title("PlanExecutor skips the chronicler entirely when world_chronicler is None")
    async def test_chronicler_skipped_when_absent(self):
        executor, gs, _ = _executor()

        await _run(executor, "EXPLORE", "explore the forum", delegate=["scene_builder"])

        assert gs.world_state.threads == []
        assert gs.world_state.world_mood is None
        assert gs.world_state.last_chronicled_scene == 0

    @allure.title("PlanExecutor does NOT call the chronicler on a CONTINUATION turn with no new scene")
    async def test_chronicler_not_called_on_continuation(self):
        chronicler = make_mock_agent(_chronicle())
        executor, gs, _ = _executor(world_chronicler=chronicler)
        _continue_in_forum(gs)

        # TALK is not a scene-changing action, so the chronicler gate short-circuits.
        await _run(executor, "TALK", "greet the guard", delegate=["actor"], targets=[])

        chronicler.execute.assert_not_awaited()
        assert gs.world_state.threads == []
        assert gs.world_state.last_chronicled_scene == 0


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("World Chronicler wiring")
@allure.story("Thread updates")
class TestApplyThreadUpdates:
    @allure.title("_apply_thread_updates bumps last_advanced_scene and honours status changes by UUID")
    def test_apply_thread_updates_matches_by_uuid(self):
        thread_a = world_state_mod.WorldThread(description="A", category="political", introduced_scene=1)
        thread_b = world_state_mod.WorldThread(description="B", category="social", introduced_scene=1)
        state = world_state_mod.WorldState(threads=[thread_a, thread_b])
        updates = [
            chronicler_schema.WorldThreadUpdate(thread_uuid=thread_a.uuid, status="resolved"),
            chronicler_schema.WorldThreadUpdate(thread_uuid=thread_b.uuid),
        ]
        director_execution._apply_thread_updates(state, updates, current_scene=5)

        assert thread_a.status == "resolved"
        assert thread_a.last_advanced_scene == 5
        assert thread_b.status == "open"
        assert thread_b.last_advanced_scene == 5

    @allure.title("_apply_thread_updates silently ignores updates whose UUID does not match any thread")
    def test_apply_thread_updates_ignores_unknown_uuid(self):
        thread = world_state_mod.WorldThread(description="A", category="political", introduced_scene=1)
        state = world_state_mod.WorldState(threads=[thread])
        updates = [chronicler_schema.WorldThreadUpdate(thread_uuid=make_uuid("does-not-exist"), status="resolved")]
        director_execution._apply_thread_updates(state, updates, current_scene=7)

        assert thread.status == "open"
        assert thread.last_advanced_scene == 0
