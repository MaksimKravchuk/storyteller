"""Tests for EffectApplier across every supported effect type."""

from __future__ import annotations

from typing import Any

import allure
import pytest

from knowledge import graph as graph_mod, node as node_mod
from models import game_state as game_state_mod, location as location_mod, npc_card as npc_card_mod, scene as scene_mod
from tests import _factories as _factories_mod, _uuid_helpers as _uuid_helpers_mod
from timeline import effect_applier as effect_applier_mod, event as event_mod

KnowledgeGraph = graph_mod.KnowledgeGraph
CanonSource = node_mod.CanonSource
KnowledgeScope = node_mod.KnowledgeScope
KnowledgeSource = node_mod.KnowledgeSource
GameState = game_state_mod.GameState
Location = location_mod.Location
NPCCard = npc_card_mod.NPCCard
Scene = scene_mod.Scene
SceneNPC = scene_mod.SceneNPC
make_game_state = _factories_mod.make_game_state
make_uuid = _uuid_helpers_mod.make_uuid
EffectApplier = effect_applier_mod.EffectApplier
EventEffect = event_mod.EventEffect

pytestmark = [allure.epic("Game Timeline"), allure.feature("Effect application")]

_LOC_1 = make_uuid("loc-1")
_LOC_2 = make_uuid("loc-2")


def _apply(
    gs: GameState,
    effect_type: str,
    target_id: Any,
    graph: KnowledgeGraph | None = None,
    **effect_data: object,
) -> None:
    """Apply one ``EventEffect`` to ``gs`` (over a fresh graph unless one is given)."""
    effect = EventEffect(effect_type=effect_type, target_id=target_id, effect_data=effect_data)
    EffectApplier(gs, KnowledgeGraph() if graph is None else graph).apply(effect)


def _make_game_state_with_npc(npc: NPCCard) -> GameState:
    gs = make_game_state()
    gs.npcs[npc.uuid] = npc
    return gs


class TestChangeStatusEffect:
    @allure.story("Change status")
    @allure.title("CHANGE_STATUS effect updates the target NPC's physical_status field in place")
    def test_changes_physical_status(self):
        npc = NPCCard(name="Guard", occupation="guard", physical_status="wounded")
        gs = _make_game_state_with_npc(npc)

        _apply(gs, "CHANGE_STATUS", npc.uuid, npc_id=npc.uuid, status="healthy")
        assert npc.physical_status == "healthy"

    @allure.story("No-op on missing target")
    @allure.title("CHANGE_STATUS effect targeting an unknown NPC UUID is silently ignored without raising")
    def test_noop_when_npc_not_found(self):
        npc = NPCCard(name="Guard", occupation="guard")
        gs = _make_game_state_with_npc(npc)

        # Should not raise
        _apply(
            gs,
            "CHANGE_STATUS",
            str(make_uuid("nonexistent-uuid")),
            npc_id=str(make_uuid("nonexistent-uuid")),
            status="wounded",
        )
        assert npc.physical_status == "healthy"

    @allure.story("Change status")
    @allure.title("CHANGE_STATUS effect accepts free-form multi-word status strings like 'wounded left arm'")
    def test_sets_multi_word_status(self):
        npc = NPCCard(name="Guard", occupation="guard")
        gs = _make_game_state_with_npc(npc)

        _apply(gs, "CHANGE_STATUS", npc.uuid, npc_id=npc.uuid, status="wounded left arm")
        assert npc.physical_status == "wounded left arm"


@allure.story("Move NPC")
class TestMoveNpcEffect:
    @allure.title("MOVE_NPC removes the NPC from the old location and adds them to the new one")
    def test_moves_between_locations(self):
        npc = NPCCard(name="Marcus", occupation="guard", location_id=_LOC_1)
        gs = _make_game_state_with_npc(npc)
        gs.locations[_LOC_1] = Location(name="Gate")
        gs.locations[_LOC_1].npcs_present.append(npc.uuid)
        gs.locations[_LOC_2] = Location(name="Forum")

        _apply(gs, "MOVE_NPC", npc.uuid, npc_id=npc.uuid, to_location_id=str(_LOC_2))

        assert npc.location_id == _LOC_2
        assert npc.uuid not in gs.locations[_LOC_1].npcs_present
        assert npc.uuid in gs.locations[_LOC_2].npcs_present

    @allure.title("MOVE_NPC into the current scene's location adds the NPC to scene.npcs_present")
    def test_adds_npc_to_current_scene_on_arrival(self):
        npc = NPCCard(name="Marcus", occupation="guard", location_id=_LOC_1)
        gs = _make_game_state_with_npc(npc)
        gs.locations[_LOC_1] = Location(name="Gate")
        gs.locations[_LOC_2] = Location(name="Forum")
        gs.current_scene = Scene(location_id=_LOC_2)

        _apply(gs, "MOVE_NPC", npc.uuid, npc_id=npc.uuid, to_location_id=str(_LOC_2))

        assert any(snpc.uuid == npc.uuid for snpc in gs.current_scene.npcs_present)

    @allure.title("MOVE_NPC does not duplicate a scene NPC entry when the NPC is already present")
    def test_does_not_duplicate_scene_npc(self):
        npc = NPCCard(name="Marcus", occupation="guard", location_id=_LOC_1)
        gs = _make_game_state_with_npc(npc)
        gs.locations[_LOC_1] = Location(name="Gate")
        gs.locations[_LOC_2] = Location(name="Forum")
        gs.current_scene = Scene(
            location_id=_LOC_2,
            npcs_present=[SceneNPC(role="guard", uuid=npc.uuid)],
        )

        _apply(gs, "MOVE_NPC", npc.uuid, npc_id=npc.uuid, to_location_id=str(_LOC_2))

        assert sum(1 for snpc in gs.current_scene.npcs_present if snpc.uuid == npc.uuid) == 1

    @allure.title("MOVE_NPC is silently ignored when the target NPC does not exist")
    def test_noop_on_missing_npc(self):
        gs = make_game_state()

        # Should not raise even though the NPC is not in game_state.
        _apply(gs, "MOVE_NPC", str(make_uuid("ghost")), npc_id=str(make_uuid("ghost")), to_location_id=str(_LOC_2))


class TestItemEffects:
    @allure.story("Add item")
    @allure.title("ADD_ITEM appends the item to the target NPC's inventory")
    def test_add_item(self):
        npc = NPCCard(name="Marcus", occupation="guard")
        gs = _make_game_state_with_npc(npc)

        _apply(gs, "ADD_ITEM", npc.uuid, npc_id=npc.uuid, item="sword")
        assert "sword" in npc.inventory

    @allure.story("Add item")
    @allure.title("ADD_ITEM is a no-op when the item string is empty")
    def test_add_item_empty_item_is_noop(self):
        npc = NPCCard(name="Marcus", occupation="guard")
        gs = _make_game_state_with_npc(npc)

        _apply(gs, "ADD_ITEM", npc.uuid, npc_id=npc.uuid, item="")
        assert npc.inventory == []

    @allure.story("Remove item")
    @allure.title("REMOVE_ITEM drops an existing item from the NPC's inventory")
    def test_remove_item(self):
        npc = NPCCard(name="Marcus", occupation="guard", inventory=["sword"])
        gs = _make_game_state_with_npc(npc)

        _apply(gs, "REMOVE_ITEM", npc.uuid, npc_id=npc.uuid, item="sword")
        assert "sword" not in npc.inventory

    @allure.story("Remove item")
    @allure.title("REMOVE_ITEM silently ignores items the NPC does not currently hold")
    def test_remove_item_absent_is_noop(self):
        npc = NPCCard(name="Marcus", occupation="guard", inventory=["shield"])
        gs = _make_game_state_with_npc(npc)

        _apply(gs, "REMOVE_ITEM", npc.uuid, npc_id=npc.uuid, item="sword")
        assert npc.inventory == ["shield"]


@allure.story("Add knowledge")
class TestAddKnowledgeEffect:
    @allure.title("ADD_KNOWLEDGE inserts a FACT KnowledgeNode into the graph with scope/tags/location")
    def test_adds_node_with_scope_and_tags(self):
        gs = make_game_state()
        graph = KnowledgeGraph()

        _apply(
            gs,
            "ADD_KNOWLEDGE",
            "",
            graph=graph,
            content="The bridge has collapsed",
            scope="city",
            tags=["news"],
            location_id=str(_LOC_1),
        )

        nodes = graph.all_nodes()
        assert len(nodes) == 1
        assert nodes[0].text == "The bridge has collapsed"
        assert nodes[0].scope == KnowledgeScope.CITY
        assert nodes[0].source == KnowledgeSource.FACT
        assert nodes[0].canon == CanonSource.SESSION
        assert nodes[0].tags == ["news"]
        assert nodes[0].location_id == _LOC_1

    @allure.title("ADD_KNOWLEDGE defaults to LOCAL scope when 'scope' is omitted")
    def test_defaults_to_local_scope(self):
        graph = KnowledgeGraph()
        _apply(make_game_state(), "ADD_KNOWLEDGE", "", graph=graph, content="A rumor")
        assert graph.all_nodes()[0].scope == KnowledgeScope.LOCAL

    @allure.title("ADD_KNOWLEDGE is a no-op when content is empty")
    def test_empty_content_is_noop(self):
        graph = KnowledgeGraph()
        _apply(make_game_state(), "ADD_KNOWLEDGE", "", graph=graph, content="")
        assert graph.all_nodes() == []

    @allure.title("ADD_KNOWLEDGE writes nothing when the content key is absent entirely")
    def test_missing_content_key_is_noop(self):
        graph = KnowledgeGraph()
        _apply(make_game_state(), "ADD_KNOWLEDGE", "", graph=graph, scope="city")
        assert graph.all_nodes() == []


@allure.story("Change attribute")
class TestChangeAttributeEffect:
    @allure.title("CHANGE_ATTRIBUTE updates an NPC's attribute dict in place")
    def test_updates_attribute(self):
        npc = NPCCard(name="Marcus", occupation="guard", attributes={"strength": 5})
        gs = _make_game_state_with_npc(npc)

        _apply(gs, "CHANGE_ATTRIBUTE", npc.uuid, attribute="strength", value=8)
        assert npc.attributes["strength"] == 8

    @allure.title("CHANGE_ATTRIBUTE is a no-op when attribute name is empty")
    def test_empty_attribute_is_noop(self):
        npc = NPCCard(name="Marcus", occupation="guard", attributes={"strength": 5})
        gs = _make_game_state_with_npc(npc)

        _apply(gs, "CHANGE_ATTRIBUTE", npc.uuid, attribute="", value=99)
        assert npc.attributes == {"strength": 5}


@allure.story("Remove NPC")
class TestRemoveNpcEffect:
    @allure.title("REMOVE_NPC drops the NPC from game_state, its location, and the current scene")
    def test_removes_npc_fully(self):
        npc = NPCCard(name="Marcus", occupation="guard", location_id=_LOC_1)
        gs = _make_game_state_with_npc(npc)
        gs.locations[_LOC_1] = Location(name="Gate")
        gs.locations[_LOC_1].npcs_present.append(npc.uuid)
        gs.current_scene = Scene(
            location_id=_LOC_1,
            npcs_present=[SceneNPC(role="guard", uuid=npc.uuid)],
        )

        _apply(gs, "REMOVE_NPC", npc.uuid)

        assert npc.uuid not in gs.npcs
        assert npc.uuid not in gs.locations[_LOC_1].npcs_present
        assert all(snpc.uuid != npc.uuid for snpc in gs.current_scene.npcs_present)

    @allure.title("REMOVE_NPC targeting an unknown NPC is a silent no-op")
    def test_noop_on_missing_npc(self):
        gs = make_game_state()

        _apply(gs, "REMOVE_NPC", str(make_uuid("ghost")))


class TestUnknownEffect:
    @allure.story("Unknown effect type")
    @allure.title("Unknown effect types like SPAWN_NPC are silently skipped by the applier")
    def test_unknown_effect_is_skipped(self):
        gs = make_game_state()

        # SPAWN_NPC is handled by Director, not EffectApplier — it must not raise.
        _apply(gs, "SPAWN_NPC", "", npc_request="merchant")


_OTHER_ID = make_uuid("some-other-id")


_NPC_ID_CASES = (
    pytest.param("ADD_ITEM", {}, {"item": "sword"}, "inventory", ["sword"], id="ADD_ITEM"),
    pytest.param("REMOVE_ITEM", {"inventory": ["sword"]}, {"item": "sword"}, "inventory", [], id="REMOVE_ITEM"),
    pytest.param(
        "CHANGE_STATUS",
        {"physical_status": "healthy"},
        {"status": "wounded"},
        "physical_status",
        "wounded",
        id="CHANGE_STATUS",
    ),
    pytest.param(
        "MOVE_NPC", {"location_id": _LOC_1}, {"to_location_id": str(_LOC_2)}, "location_id", _LOC_2, id="MOVE_NPC"
    ),
)


@allure.story("npc_id resolution")
class TestNpcIdResolution:
    """The npc_id effect_data key takes priority; target_id is only the fallback.

    Tests where target_id == npc_id cannot tell the two apart — these pin
    the resolution by making them differ, and by omitting npc_id entirely.
    """

    @allure.title("{effect_type} applies to the npc_id NPC even when target_id points elsewhere")
    @pytest.mark.parametrize(("effect_type", "npc_fields", "data", "attr", "expected"), _NPC_ID_CASES)
    def test_prefers_npc_id_over_target_id(self, effect_type, npc_fields, data, attr, expected):
        npc = NPCCard(name="Marcus", occupation="guard", **npc_fields)
        gs = _make_game_state_with_npc(npc)
        gs.locations[_LOC_1] = Location(name="Gate")
        gs.locations[_LOC_2] = Location(name="Forum")

        _apply(gs, effect_type, str(_OTHER_ID), npc_id=str(npc.uuid), **data)
        assert getattr(npc, attr) == expected

    @allure.title("{effect_type} falls back to target_id when no npc_id key is present")
    @pytest.mark.parametrize(("effect_type", "npc_fields", "data", "attr", "expected"), _NPC_ID_CASES)
    def test_falls_back_to_target_id(self, effect_type, npc_fields, data, attr, expected):
        npc = NPCCard(name="Marcus", occupation="guard", **npc_fields)
        gs = _make_game_state_with_npc(npc)
        gs.locations[_LOC_1] = Location(name="Gate")
        gs.locations[_LOC_2] = Location(name="Forum")

        _apply(gs, effect_type, str(npc.uuid), **data)
        assert getattr(npc, attr) == expected

    @allure.title("{effect_type} with no payload key leaves the NPC's {attr} untouched")
    @pytest.mark.parametrize(
        ("effect_type", "npc_fields", "attr", "expected"),
        [
            pytest.param("ADD_ITEM", {}, "inventory", [], id="ADD_ITEM"),
            # Pins the empty-string default: a non-empty default would be matched against
            # inventory and could drop an item when the effect carries no "item" key at all.
            pytest.param("REMOVE_ITEM", {"inventory": ["XXXX"]}, "inventory", ["XXXX"], id="REMOVE_ITEM"),
            pytest.param("CHANGE_STATUS", {"physical_status": "healthy"}, "physical_status", "healthy", id="STATUS"),
        ],
    )
    def test_missing_payload_key_is_noop(self, effect_type, npc_fields, attr, expected):
        npc = NPCCard(name="Marcus", occupation="guard", **npc_fields)
        gs = _make_game_state_with_npc(npc)

        _apply(gs, effect_type, str(npc.uuid), npc_id=str(npc.uuid))
        assert getattr(npc, attr) == expected


@allure.story("Attribute defaults")
class TestChangeAttributeDefaults:
    @allure.title("CHANGE_ATTRIBUTE with no value key writes the numeric default of 0")
    def test_missing_value_defaults_to_zero(self):
        npc = NPCCard(name="Marcus", occupation="guard", attributes={"strength": 5})
        gs = _make_game_state_with_npc(npc)

        _apply(gs, "CHANGE_ATTRIBUTE", str(npc.uuid), attribute="strength")
        assert npc.attributes["strength"] == 0

    @allure.title("CHANGE_ATTRIBUTE with no attribute key is a no-op")
    def test_missing_attribute_key_is_noop(self):
        npc = NPCCard(name="Marcus", occupation="guard", attributes={"strength": 5})
        gs = _make_game_state_with_npc(npc)

        _apply(gs, "CHANGE_ATTRIBUTE", str(npc.uuid), value=9)
        assert npc.attributes == {"strength": 5}


class TestMoveAndRemoveLocationGuards:
    @allure.story("Stale location")
    @allure.title("MOVE_NPC tolerates an NPC whose current location is no longer registered")
    def test_move_npc_with_stale_origin_does_not_raise(self):
        # npc.location_id (_LOC_2) is NOT in gs.locations — the `is not None AND in locations`
        # guard must short-circuit on the membership half rather than index a missing key.
        npc = NPCCard(name="Marcus", occupation="guard", location_id=_LOC_2)
        gs = _make_game_state_with_npc(npc)
        gs.locations[_LOC_1] = Location(name="Gate")

        _apply(gs, "MOVE_NPC", str(npc.uuid), npc_id=str(npc.uuid), to_location_id=str(_LOC_1))
        assert npc.location_id == _LOC_1
        assert npc.uuid in gs.locations[_LOC_1].npcs_present

    @allure.story("Scene role")
    @allure.title("MOVE_NPC into the scene labels the arrival with the NPC's occupation, not their name")
    def test_arrival_scene_role_is_occupation(self):
        npc = NPCCard(name="Marcus", occupation="guard", location_id=_LOC_1)
        gs = _make_game_state_with_npc(npc)
        gs.locations[_LOC_1] = Location(name="Gate")
        gs.locations[_LOC_2] = Location(name="Forum")
        gs.current_scene = Scene(location_id=_LOC_2)

        _apply(gs, "MOVE_NPC", str(npc.uuid), npc_id=str(npc.uuid), to_location_id=str(_LOC_2))
        arrival = next(snpc for snpc in gs.current_scene.npcs_present if snpc.uuid == npc.uuid)
        assert arrival.role == "guard"

    @allure.story("Stale location")
    @allure.title("REMOVE_NPC tolerates an NPC whose current location is no longer registered")
    def test_remove_npc_with_stale_location_does_not_raise(self):
        npc = NPCCard(name="Marcus", occupation="guard", location_id=_LOC_2)
        gs = _make_game_state_with_npc(npc)
        gs.locations[_LOC_1] = Location(name="Gate")

        _apply(gs, "REMOVE_NPC", str(npc.uuid))
        assert npc.uuid not in gs.npcs


def _state_with_location(loc_id) -> GameState:
    gs = make_game_state()
    gs.locations[loc_id] = Location(name="Workshop")
    return gs


@allure.story("Object damage")
class TestObjectDamageResolution:
    @allure.title("APPLY_OBJECT_DAMAGE uses the location_id key over target_id when both are present")
    def test_prefers_location_id_key_over_target_id(self):
        gs = _state_with_location(_LOC_1)

        _apply(
            gs,
            "APPLY_OBJECT_DAMAGE",
            str(_OTHER_ID),
            location_id=str(_LOC_1),
            object_key="window",
            state_description="shattered",
        )
        assert gs.locations[_LOC_1].object_states == {"window": "shattered"}

    @allure.title("APPLY_OBJECT_DAMAGE with no object_key records nothing")
    def test_missing_object_key_records_nothing(self):
        gs = _state_with_location(_LOC_1)

        _apply(gs, "APPLY_OBJECT_DAMAGE", str(_LOC_1), state_description="shattered")
        assert gs.locations[_LOC_1].object_states == {}

    @allure.title("APPLY_OBJECT_DAMAGE with no state_description records nothing")
    def test_missing_state_description_records_nothing(self):
        gs = _state_with_location(_LOC_1)

        _apply(gs, "APPLY_OBJECT_DAMAGE", str(_LOC_1), object_key="window")
        assert gs.locations[_LOC_1].object_states == {}


# KER-16 — ``APPLY_OBJECT_DAMAGE`` is the timeline-pipeline entry point for writing into
# ``Location.object_states``. These pin the happy path and every no-op guard so a misrouted
# or under-specified effect cannot corrupt the location dict or raise.
_EFFECT_TYPE = "APPLY_OBJECT_DAMAGE"
_LOCATION_ID = make_uuid("tavern")
_OBJECT_KEY = "shutter"
_STATE_DESC = "splintered; frame torn loose"


def _damage_state() -> GameState:
    gs = make_game_state()
    gs.locations[_LOCATION_ID] = Location(uuid=_LOCATION_ID, name="Tavern")
    return gs


class TestApplyObjectDamageEffect:
    @allure.story("Apply object damage")
    @allure.title("APPLY_OBJECT_DAMAGE writes the state description into Location.object_states under object_key")
    def test_writes_state_into_location(self):
        gs = _damage_state()
        _apply(
            gs,
            _EFFECT_TYPE,
            _LOCATION_ID,
            location_id=_LOCATION_ID,
            object_key=_OBJECT_KEY,
            state_description=_STATE_DESC,
        )

        assert gs.locations[_LOCATION_ID].object_states == {_OBJECT_KEY: _STATE_DESC}

    @allure.story("Apply object damage")
    @allure.title("APPLY_OBJECT_DAMAGE overwrites the prior state when the same object_key is written twice")
    def test_overwrites_existing_entry(self):
        gs = _damage_state()
        gs.locations[_LOCATION_ID].object_states[_OBJECT_KEY] = "cracked"
        _apply(
            gs,
            _EFFECT_TYPE,
            _LOCATION_ID,
            location_id=_LOCATION_ID,
            object_key=_OBJECT_KEY,
            state_description=_STATE_DESC,
        )

        assert gs.locations[_LOCATION_ID].object_states[_OBJECT_KEY] == _STATE_DESC

    @allure.story("Apply object damage")
    @allure.title("APPLY_OBJECT_DAMAGE falls back to target_id when effect_data omits location_id")
    def test_target_id_fallback_for_location(self):
        gs = _damage_state()
        _apply(gs, _EFFECT_TYPE, _LOCATION_ID, object_key=_OBJECT_KEY, state_description=_STATE_DESC)

        assert gs.locations[_LOCATION_ID].object_states == {_OBJECT_KEY: _STATE_DESC}

    @allure.story("No-op on missing target")
    @allure.title("APPLY_OBJECT_DAMAGE targeting an unknown location_id is silently ignored without raising")
    def test_noop_when_location_missing(self):
        gs = _damage_state()
        nonexistent = make_uuid("nonexistent")
        _apply(
            gs,
            _EFFECT_TYPE,
            str(nonexistent),
            location_id=str(nonexistent),
            object_key=_OBJECT_KEY,
            state_description=_STATE_DESC,
        )

        assert gs.locations[_LOCATION_ID].object_states == {}

    @allure.story("No-op on missing target")
    @allure.title("APPLY_OBJECT_DAMAGE with an empty object_key leaves the location's object_states untouched")
    def test_noop_when_object_key_empty(self):
        gs = _damage_state()
        _apply(gs, _EFFECT_TYPE, _LOCATION_ID, location_id=_LOCATION_ID, object_key="", state_description=_STATE_DESC)

        assert gs.locations[_LOCATION_ID].object_states == {}

    @allure.story("No-op on missing target")
    @allure.title("APPLY_OBJECT_DAMAGE with an empty state_description leaves the location's object_states untouched")
    def test_noop_when_state_description_empty(self):
        gs = _damage_state()
        _apply(gs, _EFFECT_TYPE, _LOCATION_ID, location_id=_LOCATION_ID, object_key=_OBJECT_KEY, state_description="")

        assert gs.locations[_LOCATION_ID].object_states == {}

    @allure.story("No-op on missing target")
    @allure.title("APPLY_OBJECT_DAMAGE on an unknown location warns with both the location_id and target_id")
    def test_unknown_location_warning_names_both_ids(self, loguru_sink):
        # Drives the same unknown-location branch as test_noop_when_location_missing
        # (no new lines covered), but asserts the warning *content* so the
        # message-template and interpolated-arg mutations on that branch die
        # instead of surviving as "warning-only" no-ops.
        gs = _damage_state()
        nonexistent = make_uuid("nonexistent")
        _apply(
            gs,
            _EFFECT_TYPE,
            str(nonexistent),
            location_id=str(nonexistent),
            object_key=_OBJECT_KEY,
            state_description=_STATE_DESC,
        )

        warnings = [rec for rec in loguru_sink if rec["level"].name == "WARNING"]
        assert len(warnings) == 1
        # loguru renders the message eagerly, so record["message"] is the
        # final string with the {0}/{1} slots already interpolated.
        rendered = warnings[0]["message"]
        # startswith (not substring) so a message wrapped with extra chars
        # (e.g. "XX...XX") cannot pass.
        assert rendered.startswith("APPLY_OBJECT_DAMAGE dropped: unknown location_id=")
        # location_id and target_id are distinct interpolation slots; both
        # carry the id here, so it must appear *twice* — kills the
        # ``location_id``->None and ``target_id``->None arg mutations as
        # well as the message-template string mutations.
        assert rendered.count(str(nonexistent)) == 2
