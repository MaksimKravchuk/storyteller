"""Tests for Director context formatting — NPC labels with physical status."""

from __future__ import annotations

import allure
import pytest

from cast.director_context import ContextFormatter, format_npcs_present
from cast.player_context import format_player_appearance, format_player_inventory
from models.game_state import GameState, PlayerState
from models.npc_card import NPCCard
from models.scene import Scene, SceneNPC
from models.scene_action_log import ActorKind, SceneActionEntry
from models.visible_entity import VisibleEntity
from tests import _factories, _uuid_helpers
from tests._cast_helpers import CapturingPerformer


pytestmark = [allure.epic("NPC Interaction"), allure.feature("Director context formatting")]

_GUARD_NAME = "Guard"
_GUARD = "guard"
_LOC = _uuid_helpers.make_uuid("loc1")
_CRASSUS_LOOK = "Broad-shouldered, segmented armour, helmet"


def _make_game_state_with_npcs(npc_list: list[NPCCard]) -> GameState:
    gs = _factories.make_game_state()
    gs.setting.technologies = ["aqueducts", "wax tablets"]
    gs.setting.social_structure = "senators, equites, plebs, freedmen, and enslaved people"
    for npc in npc_list:
        gs.npcs[npc.uuid] = npc
    return gs


def _guard(status: str) -> tuple[str, str, str, str]:
    return (_GUARD_NAME, _GUARD, status, "")


_NPC_LINE_CASES = (
    pytest.param(
        "A healthy NPC with no appearance renders as a name-and-occupation bullet line",
        [_guard("healthy")],
        "- Guard, guard",
        id="healthy_npc_shows_name_only",
    ),
    pytest.param(
        "A wounded NPC renders the physical status suffix in its bullet line",
        [_guard("wounded left arm")],
        "- Guard, guard (wounded left arm)",
        id="wounded_npc_shows_status",
    ),
    pytest.param(
        "Each NPC renders on its own bullet line so the Director can disambiguate them",
        [_guard("barely standing"), ("Merchant", "merchant", "healthy", "")],
        "- Guard, guard (barely standing)\n- Merchant, merchant",
        id="mixed_healthy_and_wounded",
    ),
    pytest.param(
        "Appearance is appended after an em-dash so player references like 'guy in helmet' resolve",
        [
            ("Crassus", _GUARD, "healthy", "{0}, gladius at the hip".format(_CRASSUS_LOOK)),
            ("Tertius", "beggar", "healthy", "Gaunt, ragged tunic, dirty cloak"),
        ],
        "- Crassus, guard — {0}, gladius at the hip\n- Tertius, beggar — Gaunt, ragged tunic, dirty cloak".format(
            _CRASSUS_LOOK,
        ),
        id="appearance_included_in_line",
    ),
    pytest.param(
        "A wounded NPC with appearance renders as '- Name, occupation (status) — appearance'",
        [("Crassus", _GUARD, "wounded left arm", _CRASSUS_LOOK)],
        "- Crassus, guard (wounded left arm) — {0}".format(_CRASSUS_LOOK),
        id="wounded_with_appearance",
    ),
    pytest.param(
        "The NPC's occupation follows its name so role references like 'the forum guard' resolve",
        [("Marcus", "forum guard", "healthy", "")],
        "- Marcus, forum guard",
        id="occupation_included_in_line",
    ),
)


@allure.story("NPC label formatting")
class TestFormatNpcsPresent:
    @allure.title("{title}")
    @pytest.mark.parametrize(("title", "specs", "expected"), _NPC_LINE_CASES)
    def test_npc_lines(self, title: str, specs: list[tuple[str, str, str, str]], expected: str) -> None:
        npcs = [
            NPCCard(name=name, occupation=occupation, physical_status=status, appearance=look)
            for name, occupation, status, look in specs
        ]
        gs = _make_game_state_with_npcs(npcs)
        scene = Scene(
            location_id=_LOC,
            npcs_present=[SceneNPC(role=npc.occupation, uuid=npc.uuid) for npc in npcs],
        )
        assert format_npcs_present(scene, gs) == expected

    @allure.title("When every SceneNPC's UUID is unknown, the formatter falls back to 'None'")
    def test_unregistered_npcs_return_none(self):
        gs = _make_game_state_with_npcs([])
        scene = Scene(
            location_id=_LOC,
            npcs_present=[SceneNPC(role=_GUARD, uuid=_uuid_helpers.make_uuid("ghost-uuid"))],
        )
        assert format_npcs_present(scene, gs) == "None"

    @allure.title("When the scene is None, the NPC-present formatter returns the literal string 'None'")
    def test_no_scene_returns_none(self):
        gs = _make_game_state_with_npcs([])
        assert format_npcs_present(None, gs) == "None"


@allure.story("Turn log snapshot")
class TestAppendTurnLogsVisibleEntities:
    @allure.title("sync_context sends recent scene-action log entries to the Director prompt")
    def test_sync_context_includes_scene_action_log_history(self) -> None:
        gs = _make_game_state_with_npcs([])
        gs.scene_action_log.append(
            SceneActionEntry(
                actor_kind=ActorKind.PLAYER,
                actor_uuid=gs.player.uuid,
                actor_name=gs.player.name,
                action_type="EXPLORE",
                description="I mark the loose blue tile with chalk.",
                game_clock=gs.game_clock,
            ),
        )
        performer = CapturingPerformer()

        ContextFormatter(gs).sync_context(performer)

        assert (
            performer.kwargs["scene_history_summary"]
            == "- Player looks around, doing: I mark the loose blue tile with chalk."
        )

    @allure.title("append_turn_logs snapshots last_visible_entities into the new conversation_log entry")
    def test_visible_entities_serialized_into_log(self) -> None:
        gs = _make_game_state_with_npcs([])
        gs.last_visible_entities = [
            VisibleEntity(kind="npc", id="npc-1", names=["an armed man"]),
            VisibleEntity(kind="poi", id="poi-1", names=["notice board", "board"]),
        ]
        ContextFormatter(gs).append_turn_logs("look", "You see the gate.", "EXPLORE")
        entry = gs.conversation_log[-1]
        assert entry["visible_entities"] == [
            {"kind": "npc", "id": "npc-1", "names": ["an armed man"]},
            {"kind": "poi", "id": "poi-1", "names": ["notice board", "board"]},
        ]

    @allure.title("append_turn_logs writes an empty visible_entities list when the narrator produced none")
    def test_empty_visible_entities_still_serialized(self) -> None:
        gs = _make_game_state_with_npcs([])
        ContextFormatter(gs).append_turn_logs("look", "Silence.", "EXPLORE")
        assert gs.conversation_log[-1]["visible_entities"] == []


@allure.story("Player character context")
class TestPlayerCharacterContext:
    @allure.title("format_player_appearance returns 'unremarkable' when the player has no appearance set")
    def test_default_appearance(self):
        player = PlayerState()
        assert format_player_appearance(player) == "unremarkable"

    @allure.title("format_player_appearance returns the player's appearance verbatim when set")
    def test_appearance_round_trip(self):
        player = PlayerState(appearance="grey hoodie")
        assert format_player_appearance(player) == "grey hoodie"

    @allure.title("format_player_inventory returns 'nothing of note' for an empty inventory")
    def test_default_inventory(self):
        player = PlayerState()
        assert format_player_inventory(player) == "nothing of note"

    @allure.title("format_player_inventory comma-joins inventory items in their stored order")
    def test_inventory_joined(self):
        player = PlayerState(inventory=["phone", "keys"])
        assert format_player_inventory(player) == "phone, keys"

    @allure.title("ContextFormatter.sync_context populates player_appearance and player_inventory on the performer")
    def test_sync_context_sets_player_vars(self):
        gs = _make_game_state_with_npcs([])
        gs.player.appearance = "grey hoodie"
        gs.player.inventory = ["phone", "keys"]

        performer = CapturingPerformer()
        ContextFormatter(gs).sync_context(performer)

        assert performer.kwargs["player_appearance"] == "grey hoodie"
        assert performer.kwargs["player_inventory"] == "phone, keys"

    @allure.title("ContextFormatter.sync_context exposes technology and social-structure setting context")
    def test_sync_context_sets_setting_worldview_vars(self):
        gs = _make_game_state_with_npcs([])

        performer = CapturingPerformer()
        ContextFormatter(gs).sync_context(performer)

        assert performer.kwargs["setting_technologies"] == "aqueducts, wax tablets"
        assert performer.kwargs["social_structure"] == "senators, equites, plebs, freedmen, and enslaved people"
