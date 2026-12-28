"""Tests for the World Reactor and :func:`cast.director.world_effects.apply_world_effects` — KER-13 regression.

These cover the INTERACT-with-object path that gives actions like
"break the window" a real handler: LLM-backed narration, a persistent
``scene_state`` delta in the knowledge graph, player inventory changes,
delayed timeline consequences, and witness memories for every initialised
scene NPC. Also includes the cross-rebuild regression that asserts a delta
survives a MOVE away + MOVE back cycle and reaches the Scene Builder's
prompt on the second visit.
"""

from __future__ import annotations

from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import allure
import pytest

from cast.director import world_effects
from cast.performers import scene_builder as sb_mod
from cast.performers import world_reactor as wr_mod
from cast.scene.place import place_key
from cast.schemas import responses as resp_mod
from cast.schemas import world_effect
from knowledge import query as _kq
from knowledge import salience as salience_presets
from knowledge import scene_state
from llm import call_logger, turn_event_logger
from models import location as location_mod
from models import scene as scene_mod
from models.inventory import inventory_entries
from tests import _cast_helpers, director_helpers

build_stage = _cast_helpers.build_stage
memory_manager_with_stub_llm = _cast_helpers.memory_manager_with_stub_llm
stub_world_reactor = _cast_helpers.stub_world_reactor
make_game_state = director_helpers.make_game_state
make_uuid = director_helpers.make_uuid
setup_npc = director_helpers.setup_npc

pytestmark = [allure.epic("Scene & Exploration"), allure.feature("Object interaction persistence"), pytest.mark.asyncio]

KnowledgeQueryEngine = _kq.KnowledgeQueryEngine
all_scene_deltas = scene_state.all_scene_deltas


def _deltas_at(graph, location_id):
    return all_scene_deltas(graph).get(location_id, [])


_SEND_JSON = "_send_json"
_NPC_UUID = make_uuid("npc-bystander")
_TAVERN = make_uuid("tavern")
_FORUM = make_uuid("forum")
_GHOST = make_uuid("ghost")


_BROKEN = "The front window is broken."


def _tavern(
    *, livia: bool = False, stub: bool = False, registered: bool = False, description: str = "The Rusty Anchor."
):
    """Tavern state; optionally seat Livia (registered graph actor), a uuid-less beggar stub, or a Location."""
    gs = make_game_state()
    npcs = []
    if livia:
        setup_npc(gs, _NPC_UUID, name="Livia", occupation="innkeeper")
        gs.knowledge_graph.register_actor_node(_NPC_UUID, label="Livia (innkeeper)")
        npcs.append(scene_mod.SceneNPC(role="innkeeper", uuid=_NPC_UUID))
    if stub:
        npcs.append(scene_mod.SceneNPC(role="beggar"))  # No uuid, no card.
    if registered:
        gs.locations[_TAVERN] = location_mod.Location(uuid=_TAVERN, name="Rusty Anchor")
    gs.current_scene = scene_mod.Scene(location_id=_TAVERN, description=description, npcs_present=npcs)
    return gs


async def _interact(gs, targets: list[str], player_action: str, *responses, reactor=None):
    """Run ``apply_world_effects`` with a World Reactor answering ``responses`` in order."""
    stage = build_stage(
        gs,
        memory_manager=memory_manager_with_stub_llm(gs.knowledge_graph),
        world_reactor=reactor or stub_world_reactor(*responses),
    )
    return await world_effects.apply_world_effects(stage, targets, player_action)


def _response(narration: str, delta: str = _BROKEN, **fields) -> world_effect.WorldEffect:
    return world_effect.WorldEffect(narration=narration, delta=delta, **fields)


def _memories(gs) -> list:
    return KnowledgeQueryEngine(gs.knowledge_graph).get_memories_held_by(_NPC_UUID)


class TestApplyWorldEffects:
    @allure.story("Narration + delta")
    @allure.title("apply_world_effects returns the effects and writes a scene_state delta to the graph")
    async def test_persists_delta_and_returns_narration(self):
        gs = _tavern(description="The Rusty Anchor, dim and smoky.")

        result = await _interact(gs, ["window"], "break the window", _response("Glass shatters with a sharp crack."))

        assert [(effect.narration, effect.delta) for effect in result] == [
            ("Glass shatters with a sharp crack.", _BROKEN)
        ]
        # all_scene_deltas only returns scene_state-tagged nodes, so the tag is implied.
        assert _deltas_at(gs.knowledge_graph, _TAVERN) == [_BROKEN]

    @allure.story("Witness memories")
    @allure.title("apply_world_effects emits a personal memory for every initialised scene NPC")
    async def test_emits_witness_memories_for_scene_npcs(self):
        gs = _tavern(livia=True)

        await _interact(gs, ["window"], "break the window", _response("Shards clatter to the boards."))

        memories = _memories(gs)
        assert len(memories) == 1
        assert "window is broken" in memories[0].text.lower()
        assert memories[0].salience == pytest.approx(salience_presets.OBJECT_INTERACTION)

    @allure.story("Empty delta")
    @allure.title("apply_world_effects skips the graph write when the LLM returns an empty delta")
    async def test_empty_delta_skips_graph_write(self):
        gs = _tavern(livia=True)

        result = await _interact(
            gs, ["wall"], "shove the wall", _response("You bump into the wall; nothing gives.", "")
        )

        assert [(effect.narration, effect.delta) for effect in result] == [
            ("You bump into the wall; nothing gives.", "")
        ]
        assert _deltas_at(gs.knowledge_graph, _TAVERN) == []
        # No delta → no witness memory either. The bystander's graph node
        # exists but has no PERSONAL_EXPERIENCE edges.
        assert _memories(gs) == []

    @allure.story("Witness memories")
    @allure.title("apply_world_effects adds the witness-memory node UUID to player.learned_facts")
    async def test_records_learned_fact_for_player(self):
        gs = _tavern(livia=True)

        await _interact(gs, ["window"], "break the window", _response("Shards clatter to the boards."))

        assert len(gs.player.learned_facts) == 1
        node = gs.knowledge_graph.get_node(next(iter(gs.player.learned_facts)))
        assert node is not None
        assert "window is broken" in node.text.lower()

    @allure.story("No World Reactor wired")
    @allure.title("apply_world_effects returns early when the cast has no world_reactor")
    async def test_no_world_reactor_returns_empty(self):
        gs = make_game_state()
        stage = build_stage(gs, memory_manager=memory_manager_with_stub_llm(gs.knowledge_graph))
        result = await world_effects.apply_world_effects(stage, ["window"], "break the window")
        assert result == []

    @allure.story("Empty target list")
    @allure.title("apply_world_effects returns early when the target list is empty")
    async def test_empty_targets_returns_empty(self):
        reactor: Any = stub_world_reactor(world_effect.WorldEffect())

        result = await _interact(make_game_state(), [], "break everything", reactor=reactor)

        assert result == []
        reactor._send_json.assert_not_awaited()

    @allure.story("Uninitialised scene stubs")
    @allure.title("apply_world_effects does not emit witness memories for uninitialised scene NPC stubs")
    async def test_uninitialised_scene_stub_skipped(self):
        gs = _tavern(stub=True)
        nodes_before = len(gs.knowledge_graph.digraph.nodes)

        await _interact(gs, ["window"], "break the window", _response("Shards clatter to the boards."))

        # Exactly one new node: the scene_state delta. No stray personal
        # memories for the uninitialised beggar stub.
        assert len(gs.knowledge_graph.digraph.nodes) - nodes_before == 1


class TestSceneBuilderDeltaInjection:
    @allure.story("Cross-rebuild persistence")
    @allure.title(
        "A scene_state delta written at location A reaches the Scene Builder prompt "
        "when the player later returns to A (KER-13 regression)",
    )
    async def test_delta_survives_move_away_and_return(self):
        """KER-13 primary regression.

        Phase 1: INTERACT "break the window" at the tavern → the
        object-interaction handler writes a ``scene_state`` delta.
        Phase 2: player MOVEs to a different location → the Scene
        Builder rebuilds the scene for somewhere else.
        Phase 3: player MOVEs back to the tavern → the Scene Builder
        rebuilds the tavern scene. The delta must still be in the graph
        *and* must reach the SceneBuilder's system prompt via the
        ``persistent_world_changes`` section so the LLM is instructed
        not to regenerate a pristine window.
        """
        gs = _tavern()

        # --- Phase 1: break the window at the tavern ---
        await _interact(gs, ["window"], "break the window", _response("Glass shatters with a sharp crack."))

        # The delta is in the graph under the tavern location.
        deltas = _deltas_at(gs.knowledge_graph, _TAVERN)
        assert len(deltas) == 1

        # --- Phase 2: MOVE to the forum ---
        builder = sb_mod.SceneBuilder(llm_client=MagicMock())
        forum_response = resp_mod.SceneResponse(
            location_id="forum",
            description="A bustling Roman Forum.",
            npcs_present=[],
            points_of_interest=["fountain"],
        )
        with patch.object(builder, _SEND_JSON, new=AsyncMock(return_value=forum_response)):
            new_scene = await builder.act("walk to the forum", {"game_state": gs})
        gs.current_scene = new_scene

        # Delta must still be queryable after the move — the scene_state
        # node is tied to location_id, not the live current_scene.
        assert len(_deltas_at(gs.knowledge_graph, _TAVERN)) == 1

        # --- Phase 3: MOVE back to the tavern ---
        # Capture the system prompt the Scene Builder renders on the
        # second visit: it must contain the broken-window delta.
        tavern_response = resp_mod.SceneResponse(
            location_id=place_key(_TAVERN),
            description="The Rusty Anchor — now with a shattered front window.",
            npcs_present=[],
            points_of_interest=["broken window"],
        )
        with patch.object(builder, _SEND_JSON, new=AsyncMock(return_value=tavern_response)):
            returned_scene = await builder.act("walk back to the tavern", {"game_state": gs})
        gs.current_scene = returned_scene

        rendered_system_prompt = builder.system_prompt_template.render(**builder._system_prompt_vars)
        assert "The front window is broken." in rendered_system_prompt
        assert place_key(_TAVERN) in rendered_system_prompt
        # Sanity: the delta did not evaporate during the round-trip.
        assert len(_deltas_at(gs.knowledge_graph, _TAVERN)) == 1


@allure.story("Dual-sink persistence")
class TestApplyWorldEffectsDualSink:
    """KER-16 — ``_persist_delta`` must write the knowledge-graph delta
    and the typed ``Location.object_states`` entry in lockstep so the
    Narrator's ``Prior damage:`` line and the SceneBuilder's
    ``known_object_states`` block never disagree.
    """

    @allure.title("{scenario}")
    @pytest.mark.parametrize(
        ("scenario", "targets", "responses", "expected_states"),
        [
            pytest.param(
                "apply_world_effects writes the delta into Location.object_states alongside the graph delta",
                ["window"],
                [_response("Glass shatters.")],
                {"window": _BROKEN},
                id="typed-and-graph",
            ),
            pytest.param(
                "apply_world_effects normalizes paraphrased object keys to a single object_states slot",
                ["Wooden_Shutter"],
                [_response("You hit the shutter.", "The wooden shutter is splintered.")],
                {"wooden shutter": "The wooden shutter is splintered."},
                id="normalized-key",
            ),
            pytest.param(
                "apply_world_effects pairs multi-target deltas with their object keys in order",
                ["window", "door"],
                [
                    _response("Glass shatters.", "The window is broken."),
                    _response("The door splinters.", "The door is splintered."),
                ],
                {"window": "The window is broken.", "door": "The door is splintered."},
                id="multi-target",
            ),
            pytest.param(
                "apply_world_effects skips both sinks when the resolved object_key is empty",
                [""],
                [_response("Nothing happens.", "Wall is cracked.")],
                {},
                id="empty-key",
            ),
        ],
    )
    async def test_object_states_sink(self, scenario, targets, responses, expected_states):
        gs = _tavern(registered=True)

        await _interact(gs, targets, "break the {}".format(" and the ".join(targets)), *responses)

        assert gs.locations[_TAVERN].object_states == expected_states
        assert len(_deltas_at(gs.knowledge_graph, _TAVERN)) == len(expected_states)

    @allure.title("apply_world_effects keeps the graph write loud when the scene's location is unregistered")
    async def test_missing_location_logs_but_writes_graph(self):
        gs = make_game_state()
        gs.current_scene = scene_mod.Scene(location_id=_GHOST, description="Nowhere.")

        await _interact(gs, ["wall"], "crack the wall", _response("The wall cracks.", "The wall is cracked."))

        # Graph write still fires — the dangling location only blocks the typed channel.
        assert len(_deltas_at(gs.knowledge_graph, _GHOST)) == 1
        assert _GHOST not in gs.locations


_GUARD_UUID = make_uuid("npc-guard")


@allure.story("World effect channels")
class TestWorldEffectChannels:
    @allure.title("inventory_add / inventory_remove edit the player's inventory (case-insensitive removal)")
    async def test_inventory_add_and_remove(self):
        gs = _tavern()
        gs.player.inventory = inventory_entries(["Torch", "Rope"])
        effect = _response(
            "You toss the torch onto the straw.", inventory_add=["Glass shard"], inventory_remove=["torch"]
        )

        await _interact(gs, ["straw"], "throw the torch onto the straw", effect)

        assert [entry.name for entry in gs.player.inventory] == ["Rope", "Glass shard"]

    @allure.title("An inventory_remove naming an item the player does not carry is ignored")
    async def test_unknown_inventory_remove_ignored(self):
        gs = _tavern()
        gs.player.inventory = inventory_entries(["Rope"])

        await _interact(gs, ["door"], "kick the door", _response("Thud.", inventory_remove=["lantern"]))

        assert [entry.name for entry in gs.player.inventory] == ["Rope"]

    @allure.title("A delayed event is scheduled as a LOCAL timeline event at the scene's place")
    async def test_delayed_event_scheduled_locally(self):
        gs = _tavern()
        gs.game_clock = 10.0
        delayed = world_effect.DelayedEventDraft(
            name="The fire spreads to the rafters",
            hours_from_now=0.25,
            on_complete_description="Flames lick the rafters.",
        )
        stage: Any = build_stage(
            gs,
            memory_manager=memory_manager_with_stub_llm(gs.knowledge_graph),
            world_reactor=stub_world_reactor(_response("The straw catches.", delayed_events=[delayed])),
        )

        await world_effects.apply_world_effects(stage, ["straw"], "set the straw alight")

        pending_events = stage.event_manager.get_pending_events()
        assert len(pending_events) == 1
        pending = pending_events[0]
        assert pending.name == "The fire spreads to the rafters"
        assert pending.location_id == _TAVERN
        assert pending.scope == "local"
        assert pending.completes_at == pytest.approx(10.25)
        assert pending.on_complete_description == "Flames lick the rafters."

    @allure.title("A delayed event with hours_from_now={hours} still resolves on the next clock advance")
    @pytest.mark.parametrize("hours", [0, -1.0])
    async def test_non_positive_delay_resolves_on_next_advance(self, hours):
        gs = _tavern()
        gs.game_clock = 10.0
        delayed = world_effect.DelayedEventDraft(
            name="Embers flare",
            hours_from_now=hours,
            on_complete_description="Sparks catch the floorboards.",
        )
        stage: Any = build_stage(
            gs,
            memory_manager=memory_manager_with_stub_llm(gs.knowledge_graph),
            world_reactor=stub_world_reactor(_response("Sparks spill.", delayed_events=[delayed])),
        )

        await world_effects.apply_world_effects(stage, ["straw"], "kick the brazier")

        completed = stage.event_manager.advance_time(0.01)
        assert [ev.name for ev in completed] == ["Embers flare"]
        assert stage.event_manager.get_pending_events() == []

    @allure.title("A witnessed delta appends a WITNESS entry to the scene action log")
    async def test_witness_entry_in_scene_log(self):
        gs = _tavern(livia=True)

        await _interact(gs, ["window"], "break the window", _response("Shards clatter to the boards."))

        witness_entries = [entry for entry in gs.scene_action_log if entry.action_type == "WITNESS"]
        assert [entry.description for entry in witness_entries] == [_BROKEN]

    @allure.title("Every target emits one object_interaction turn event with the admin-dashboard payload shape")
    async def test_object_interaction_turn_event_shape(self):
        gs = _tavern()
        call_logger.current_session_id.set("sess-world-reactor")
        turn_event_logger.reset_events()

        await _interact(gs, ["window"], "break the window", _response("Glass shatters."))

        events = [e for e in turn_event_logger.get_and_clear_events() if e["event_type"] == "object_interaction"]
        assert [e["payload"] for e in events] == [
            {
                "object_name": "window",
                "player_action": "break the window",
                "narration": "Glass shatters.",
                "delta": _BROKEN,
            },
        ]


@allure.story("Aggressive witness broadcast")
class TestAggressiveObjectInteractInScene:
    """InSceneTurn: an aggressive INTERACT that changes an object alarms neutral guards."""

    @allure.title("{scenario}")
    @pytest.mark.parametrize(
        ("scenario", "is_aggressive", "delta", "expected_mood", "expected_records"),
        [
            pytest.param("Aggressive smash bumps a neutral guard", True, _BROKEN, "threatened", 1, id="smash"),
            pytest.param("Peaceful interaction leaves the guard calm", False, _BROKEN, "neutral", 0, id="peaceful"),
            pytest.param(
                "Aggressive action with no lasting change is no incident", True, "", "neutral", 0, id="no-delta"
            ),
        ],
    )
    async def test_guard_reaction(self, scenario, is_aggressive, delta, expected_mood, expected_records):
        gs = _tavern()
        setup_npc(gs, _GUARD_UUID, name="Brutus", occupation="guard")
        assert gs.current_scene is not None
        gs.current_scene.npcs_present.append(scene_mod.SceneNPC(role="guard", uuid=_GUARD_UUID))
        stage: Any = build_stage(
            gs,
            memory_manager=MagicMock(),
            world_reactor=stub_world_reactor(_response("Glass flies.", delta)),
        )
        stage.npc_turns.resolve_npc_turns = AsyncMock(return_value=[])
        plan = director_helpers.route_plan("INTERACT", targets=("window",), is_aggressive=is_aggressive)

        await _cast_helpers.run_turn(stage, plan, "smash the window")

        awaited = stage.cast.narrator.execute.await_args
        outputs = awaited.kwargs["input_data"]
        assert len(outputs.witnessed_events) == expected_records
        assert gs.npcs[_GUARD_UUID].current_mood == expected_mood
        assert outputs.object_interactions == ["Glass flies."]
        stage.cast.scene_builder.execute.assert_not_awaited()


@allure.story("Performer prompt")
class TestWorldReactorPerformer:
    @allure.title("{language} World Reactor prompt carries the action, object, scene and player inventory")
    @pytest.mark.parametrize(("language", "marker"), [("English", "Player inventory"), ("Russian", "Инвентарь игрока")])
    async def test_prompt_renders_inputs(self, language, marker):
        gs = _tavern(description="The Rusty Anchor, dim and smoky.")
        gs.player.inventory = inventory_entries(["Flint"])
        reactor = wr_mod.WorldReactor(llm_client=MagicMock(), language=language)
        reactor._send_json = AsyncMock(return_value=_response("Sparks fly."))

        effect = await reactor.execute(input_data="hearth", context={"game_state": gs, "player_action": "strike flint"})

        assert effect.narration == "Sparks fly."
        prompt = reactor._send_json.await_args_list[-1].args[0]
        for expected in ("strike flint", "hearth", "The Rusty Anchor, dim and smoky.", "Flint", marker):
            assert expected in prompt
        system = reactor.system_prompt_template.render(**reactor._system_prompt_vars)
        assert language in system


@allure.story("World effect channels")
@allure.title("Failed item actions use the session locale, including Russian aliases")
@pytest.mark.parametrize("language", ["ru", "russian", "русский"])
async def test_item_failure_locale(language):
    stage = build_stage(_tavern(), world_reactor=stub_world_reactor(_response("Lost", inventory_remove=["missing"])))
    stage.language = language
    effects = await world_effects.apply_world_effects(stage, ["key"], "drop key")
    assert effects[0].narration == "Действие с предметом не удалось."
