"""Turn-cycle wiring tests: NPCTicker departures and the WorldChronicler gate.

The deterministic NPC departure step runs on in-scene turns *after* the NPC
turns; on WAIT the World Chronicler runs after it (before narration), so a
populated ``raw_outputs.npc_departures`` list reaches both the World Chronicler
(for prompt context) and the Narrator (for the player-facing prose).

The chronicler runs on scene-entry turns (in Reflect, after the Narrator) and on
WAIT turns, and only when the cast wires one. On a miss it is skipped entirely.
"""

from __future__ import annotations

from functools import partial
from unittest.mock import AsyncMock

import allure
import pytest

from cast import schemas as _cast_schemas
from cast.director import reflect as director_reflect
from models import (
    game_state as gs_mod,
)
from models import (
    location as location_mod,
)
from models import (
    npc_card as npc_card_mod,
)
from models import (
    scene as scene_mod,
)
from models import (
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
    """Registrar used as the stage's ``register_npc``.

    A ``lambda npc: None`` registrar silently hides every freshly-generated
    NPCCard from ``gs.npcs`` — which makes ``NPCTicker._departure``
    short-circuit on every same-turn generation path and renders the
    skip_uuids feature untestable.
    """
    gs.npcs[card.uuid] = card


def _executor(game_time: str | None = None, narration: str = "Narrated.", **agents):
    """Real turn stage over a fresh state; returns ``(stage, gs, narrator)``."""
    gs = _factories.make_game_state(game_time=game_time)
    narrator = make_mock_agent(narration)
    executor = _cast_helpers.build_stage(
        gs,
        narrator=narrator,
        register_npc_fn=partial(_register_into, gs),
        **agents,
    )
    return executor, gs, narrator


async def _run(stage, action_type: str, player_action: str, **plan_kwargs) -> str:
    return await _cast_helpers.run_turn(stage, route_plan(action_type, **plan_kwargs), player_action)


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
class TestTurnCycleTickerGate:
    @allure.title("{scenario}")
    @pytest.mark.parametrize(
        ("scenario", "introduced", "present", "absent"),
        [
            pytest.param(
                "An in-scene TALK turn populates npc_departures with schedule-evicted NPCs",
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

    @allure.title("With no current scene the turn enters a new scene and the ticker never runs")
    async def test_ticker_skipped_without_scene(self):
        executor, gs, narrator = _executor(game_time="morning")
        _register_npc(gs, _BARTENDER_UUID, "Marco", "bartender")
        # No scene set up — current_scene is None.
        assert gs.current_scene is None

        await _run(executor, "TALK", "shout into the void", delegate=[], targets=[])

        assert _departures(narrator) == []

    @allure.title("On WAIT the WorldChronicler runs after the ticker and sees npc_departures")
    async def test_chronicler_sees_departures(self):
        chronicler = make_mock_agent(chronicler_schema.ChroniclerResponse())
        executor, gs, narrator = _executor(game_time="night", world_chronicler=chronicler)
        _register_npc(gs, _GUARD_UUID, "Lucia", "guard", introduced=True)
        _seed_tavern_scene(gs, _GUARD_UUID)

        await _run(executor, "WAIT", "wait", delegate=["narrator"], targets=[])

        chronicler.execute.assert_awaited_once()
        departures = _departures(chronicler)
        assert len(departures) == 1
        assert "Lucia" in departures[0]
        assert _departures(narrator) == departures


@allure.epic("NPC Interaction")
@allure.feature("NPC autonomy wiring")
@allure.story("Same-turn generation skip")
@pytest.mark.asyncio
class TestSceneEntrySeating:
    """Scene entry seats on-shift residents and fresh NPCs; it never runs the departure ticker."""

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
        executor.cast.scene_builder.execute = AsyncMock(return_value=scene)
        marco = NPCCard(name="Marco", occupation="bartender")
        executor.cast.npc_generator.execute = AsyncMock(return_value=[marco])

        await _run(executor, "EXPLORE", "step into the tavern", delegate=["scene_builder"], targets=[])

        # Marco must survive — he was generated *this* turn.
        assert len(scene.npcs_present) == 1
        assert scene.npcs_present[0].uuid == marco.uuid
        assert _departures(narrator) == []
        # Sanity: the NPCCard also made it into the game state via the real
        # registrar — if this fails the fixture is broken, not the feature.
        assert gs.npcs[marco.uuid] is marco

    @allure.title("Entering a place at night seats the fresh bartender but not the off-shift resident guard")
    async def test_scene_entry_skips_off_shift_resident(self):
        executor, gs, narrator = _executor(game_time="night")
        _register_npc(gs, _GUARD_UUID, "Lucia", "guard", introduced=True)
        gs.locations[_TAVERN] = location_mod.Location(uuid=_TAVERN, name="Rusty Anchor", npcs_present=[_GUARD_UUID])
        scene = Scene(
            location_id=_TAVERN,
            description="The Rusty Anchor after dark.",
            npcs_present=[SceneNPC(role="bartender")],
        )
        executor.cast.scene_builder.execute = AsyncMock(return_value=scene)
        marco = NPCCard(name="Marco", occupation="bartender")
        executor.cast.npc_generator.execute = AsyncMock(return_value=[marco])

        await _run(executor, "EXPLORE", "walk into the tavern", delegate=["scene_builder"], targets=[])

        remaining_uuids = [snpc.uuid for snpc in scene.npcs_present]
        assert remaining_uuids == [marco.uuid]
        assert _departures(narrator) == []

    @allure.title("Scene entry keeps both the Scene Builder's NPCs and the plan's target NPCs it generated")
    async def test_union_of_new_uuids_across_both_helpers(self):
        # Scene entry generates NPCs twice: the Scene Builder's shells, then the
        # plan's targets. Both are schedule-absent at night, and both must stay:
        # scene entry never runs the departure ticker.
        executor, _, narrator = _executor(game_time="night")
        # SceneBuilder produces one guard shell; guards are absent at night.
        scene = Scene(
            location_id=_TAVERN, description="The Rusty Anchor at night.", npcs_present=[SceneNPC(role="guard")]
        )
        executor.cast.scene_builder.execute = AsyncMock(return_value=scene)
        # npc_generator runs twice: the scenery pass → [lucia], then the targets pass → [bruno].
        lucia = NPCCard(name="Lucia", occupation="guard")
        bruno = NPCCard(name="Bruno", occupation="baker")
        executor.cast.npc_generator.execute = AsyncMock(side_effect=[[lucia], [bruno]])
        executor.dialogue.handle_dialogue = AsyncMock(return_value=([], set()))

        await _run(
            executor,
            "EXPLORE",
            "walk into the tavern and find the baker",
            delegate=["scene_builder", "npc_generator"],
            targets=["Bruno the baker"],
        )

        # Both must survive, and no Actor runs on scene entry.
        remaining_uuids = {snpc.uuid for snpc in scene.npcs_present}
        assert lucia.uuid in remaining_uuids
        assert bruno.uuid in remaining_uuids
        assert _departures(narrator) == []
        executor.dialogue.handle_dialogue.assert_not_awaited()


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
    """A continuation turn assumes a scene already exists; without it the turn enters a scene and trips the gate."""
    gs.current_scene = Scene(location_id=make_uuid("forum"), description="The bustling Forum.")


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("World Chronicler wiring")
@allure.story("Chronicler gate")
@pytest.mark.asyncio
class TestTurnCycleChroniclerGate:
    @allure.title("Reflect applies the ChroniclerResponse when a scene was entered and a chronicler is wired")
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
        pending = executor.event_manager.get_pending_events()
        assert any(ev.name == "Courier arrives with news" for ev in pending)

    @allure.title("Reflect filters unknown entity references from new Chronicler threads")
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

    @allure.title("The turn skips the chronicler entirely when world_chronicler is None")
    async def test_chronicler_skipped_when_absent(self):
        executor, gs, _ = _executor()

        await _run(executor, "EXPLORE", "explore the forum", delegate=["scene_builder"])

        assert gs.world_state.threads == []
        assert gs.world_state.world_mood is None
        assert gs.world_state.last_chronicled_scene == 0

    @allure.title("The chronicler is NOT called on an in-scene continuation turn")
    async def test_chronicler_not_called_on_continuation(self):
        chronicler = make_mock_agent(_chronicle())
        executor, gs, _ = _executor(world_chronicler=chronicler)
        _continue_in_forum(gs)

        # TALK stays in the scene, so the chronicler gate short-circuits.
        await _run(executor, "TALK", "greet the guard", delegate=["actor"], targets=[])

        chronicler.execute.assert_not_awaited()
        assert gs.world_state.threads == []
        assert gs.world_state.last_chronicled_scene == 0


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("World Chronicler wiring")
@allure.story("Thread updates")
class TestApplyThreadUpdates:
    @allure.title("apply_thread_updates bumps last_advanced_scene and honours status changes by UUID")
    def test_apply_thread_updates_matches_by_uuid(self):
        thread_a = world_state_mod.WorldThread(description="A", category="political", introduced_scene=1)
        thread_b = world_state_mod.WorldThread(description="B", category="social", introduced_scene=1)
        state = world_state_mod.WorldState(threads=[thread_a, thread_b])
        updates = [
            chronicler_schema.WorldThreadUpdate(thread_uuid=thread_a.uuid, status="resolved"),
            chronicler_schema.WorldThreadUpdate(thread_uuid=thread_b.uuid),
        ]
        director_reflect.apply_thread_updates(state, updates, current_scene=5)

        assert thread_a.status == "resolved"
        assert thread_a.last_advanced_scene == 5
        assert thread_b.status == "open"
        assert thread_b.last_advanced_scene == 5

    @allure.title("apply_thread_updates silently ignores updates whose UUID does not match any thread")
    def test_apply_thread_updates_ignores_unknown_uuid(self):
        thread = world_state_mod.WorldThread(description="A", category="political", introduced_scene=1)
        state = world_state_mod.WorldState(threads=[thread])
        updates = [chronicler_schema.WorldThreadUpdate(thread_uuid=make_uuid("does-not-exist"), status="resolved")]
        director_reflect.apply_thread_updates(state, updates, current_scene=7)

        assert thread.status == "open"
        assert thread.last_advanced_scene == 0
