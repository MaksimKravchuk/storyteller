"""Tests for cast.director.object_interaction — KER-13 regression.

These cover the INTERACT-with-object path that gives actions like
"break the window" a real handler: LLM-backed narration, a persistent
``scene_state`` delta in the knowledge graph, and witness memories
for every initialised scene NPC. Also includes the cross-rebuild
regression that asserts a delta survives a MOVE away + MOVE back
cycle and reaches the Scene Builder's prompt on the second visit.
"""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import allure
import pytest

from cast.scene.place import place_key
from cast.director import object_interaction as doi_mod
from cast.performers import scene_builder as sb_mod
from cast.schemas import responses as resp_mod
from knowledge import query as _kq, salience as salience_presets, scene_state
from models import location as location_mod, scene as scene_mod
from tests._cast_helpers import memory_manager_with_stub_llm, stub_item_generator
from tests.director_helpers import make_game_state, make_uuid, setup_npc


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


async def _interact(gs, targets: list[str], player_action: str, *responses, item_gen=None):
    """Run ``apply_object_interactions`` with an ItemGenerator answering ``responses`` in order."""
    if item_gen is None:
        item_gen = stub_item_generator(None)
        item_gen._send_json.side_effect = list(responses)
    memory_manager = memory_manager_with_stub_llm(gs.knowledge_graph)
    return await doi_mod.apply_object_interactions(item_gen, targets, player_action, gs, memory_manager)


def _response(narration: str, delta: str = _BROKEN) -> resp_mod.ObjectInteractionResponse:
    return resp_mod.ObjectInteractionResponse(narration=narration, delta=delta)


def _memories(gs) -> list:
    return KnowledgeQueryEngine(gs.knowledge_graph).get_memories_held_by(_NPC_UUID)


class TestApplyObjectInteractions:
    @allure.story("Narration + delta")
    @allure.title("apply_object_interactions returns narration strings and writes a scene_state delta to the graph")
    async def test_persists_delta_and_returns_narration(self):
        gs = _tavern(description="The Rusty Anchor, dim and smoky.")

        result = await _interact(gs, ["window"], "break the window", _response("Glass shatters with a sharp crack."))

        assert result.narrations == ["Glass shatters with a sharp crack."]
        assert result.deltas == [_BROKEN]
        # all_scene_deltas only returns scene_state-tagged nodes, so the tag is implied.
        assert _deltas_at(gs.knowledge_graph, _TAVERN) == [_BROKEN]

    @allure.story("Witness memories")
    @allure.title("apply_object_interactions emits a personal memory for every initialised scene NPC")
    async def test_emits_witness_memories_for_scene_npcs(self):
        gs = _tavern(livia=True)

        await _interact(gs, ["window"], "break the window", _response("Shards clatter to the boards."))

        memories = _memories(gs)
        assert len(memories) == 1
        assert "window is broken" in memories[0].text.lower()
        assert memories[0].salience == pytest.approx(salience_presets.OBJECT_INTERACTION)

    @allure.story("Empty delta")
    @allure.title("apply_object_interactions skips the graph write when the LLM returns an empty delta")
    async def test_empty_delta_skips_graph_write(self):
        gs = _tavern(livia=True)

        result = await _interact(
            gs, ["wall"], "shove the wall", _response("You bump into the wall; nothing gives.", "")
        )

        assert result.narrations == ["You bump into the wall; nothing gives."]
        assert result.deltas == [""]
        assert _deltas_at(gs.knowledge_graph, _TAVERN) == []
        # No delta → no witness memory either. The bystander's graph node
        # exists but has no PERSONAL_EXPERIENCE edges.
        assert _memories(gs) == []

    @allure.story("Witness memories")
    @allure.title("apply_object_interactions adds the witness-memory node UUID to player.learned_facts")
    async def test_records_learned_fact_for_player(self):
        gs = _tavern(livia=True)

        await _interact(gs, ["window"], "break the window", _response("Shards clatter to the boards."))

        assert len(gs.player.learned_facts) == 1
        node = gs.knowledge_graph.get_node(next(iter(gs.player.learned_facts)))
        assert node is not None
        assert "window is broken" in node.text.lower()

    @allure.story("No item generator wired")
    @allure.title("apply_object_interactions returns early when the cast has no item_generator")
    async def test_no_item_generator_returns_empty(self):
        gs = make_game_state()
        memory_manager = memory_manager_with_stub_llm(gs.knowledge_graph)
        result = await doi_mod.apply_object_interactions(None, ["window"], "break the window", gs, memory_manager)
        assert result.narrations == []
        assert result.deltas == []

    @allure.story("Empty target list")
    @allure.title("apply_object_interactions returns early when the target list is empty")
    async def test_empty_targets_returns_empty(self):
        item_gen = stub_item_generator(resp_mod.ObjectInteractionResponse())

        result = await _interact(make_game_state(), [], "break everything", item_gen=item_gen)

        assert result.narrations == []
        assert result.deltas == []
        item_gen._send_json.assert_not_awaited()

    @allure.story("Uninitialised scene stubs")
    @allure.title("apply_object_interactions does not emit witness memories for uninitialised scene NPC stubs")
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
class TestApplyObjectInteractionsDualSink:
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
                "apply_object_interactions writes the delta into Location.object_states alongside the graph delta",
                ["window"],
                [_response("Glass shatters.")],
                {"window": _BROKEN},
                id="typed-and-graph",
            ),
            pytest.param(
                "apply_object_interactions normalizes paraphrased object keys to a single object_states slot",
                ["Wooden_Shutter"],
                [_response("You hit the shutter.", "The wooden shutter is splintered.")],
                {"wooden shutter": "The wooden shutter is splintered."},
                id="normalized-key",
            ),
            pytest.param(
                "apply_object_interactions pairs multi-target deltas with their object keys in order",
                ["window", "door"],
                [
                    _response("Glass shatters.", "The window is broken."),
                    _response("The door splinters.", "The door is splintered."),
                ],
                {"window": "The window is broken.", "door": "The door is splintered."},
                id="multi-target",
            ),
            pytest.param(
                "apply_object_interactions skips both sinks when the resolved object_key is empty",
                [""],
                [_response("Nothing happens.", "Wall is cracked.")],
                {},
                id="empty-key",
            ),
        ],
    )
    async def test_object_states_sink(self, scenario, targets, responses, expected_states):
        gs = _tavern(registered=True)

        await _interact(gs, targets, "break the {0}".format(" and the ".join(targets)), *responses)

        assert gs.locations[_TAVERN].object_states == expected_states
        assert len(_deltas_at(gs.knowledge_graph, _TAVERN)) == len(expected_states)

    @allure.title("apply_object_interactions keeps the graph write loud when the scene's location is unregistered")
    async def test_missing_location_logs_but_writes_graph(self):
        gs = make_game_state()
        gs.current_scene = scene_mod.Scene(location_id=_GHOST, description="Nowhere.")

        await _interact(gs, ["wall"], "crack the wall", _response("The wall cracks.", "The wall is cracked."))

        # Graph write still fires — the dangling location only blocks the typed channel.
        assert len(_deltas_at(gs.knowledge_graph, _GHOST)) == 1
        assert _GHOST not in gs.locations
