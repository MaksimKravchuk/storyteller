"""Tests for procedural introduction detection.

Covers the two entry points of :mod:`cast.npc.known_npcs`:

* :func:`apply_revealed_reply` — Signal A: ``[REVEALED: ...]`` tokens of an
  Actor reply, scoped to the current scene.
* :func:`mark_player_text_introductions` — Signal B: whole-word scan of raw
  player input, run by the Director on every non-clarification turn.

Plus integration tests that drive the Director end-to-end and verify
``PlayerState.known_npcs`` is populated both via the Actor's
``[REVEALED:]`` tag *and* via the Signal B scanner after routing.
"""

from __future__ import annotations

from unittest.mock import AsyncMock
from uuid import UUID

import allure
import pytest

from cast.npc.known_npcs import apply_revealed_reply, mark_player_text_introductions
from models.game_state import GameState
from models.npc_card import NPCCard
from models.scene import Scene, SceneNPC
from tests import _factories
from tests._uuid_helpers import make_uuid
from tests.director_helpers import actor_reply, make_director, make_game_state, make_mock_actor, setup_npc

_NPC_A = make_uuid("npc-1")
_NPC_B = make_uuid("npc-2")
_NPC_OTHER_SCENE = make_uuid("npc-other")
_FORUM = make_uuid("forum")
_MARCUS = "Marcus"
_CASSIA = "Cassia"
_ACTION_TYPE = "action_type"
_TARGETS = "targets"
_NEEDS_CLARIFICATION = "needs_clarification"
_DELEGATE_TO = "delegate_to"


def _scene_with(*uuids: UUID) -> Scene:
    return _factories.make_scene(*uuids, description="The Forum.")


def _forum(*seated: tuple[UUID, str], elsewhere: tuple[UUID, str] | None = None) -> GameState:
    """Seat ``seated`` NPCs in the Forum; ``elsewhere`` exists in the world but not in the scene."""
    gs = make_game_state()
    for npc_uuid, name in [*seated, *([elsewhere] if elsewhere else [])]:
        setup_npc(gs, npc_uuid, name=name, occupation="legionary")
    gs.current_scene = _scene_with(*(npc_uuid for npc_uuid, _ in seated))
    return gs


@allure.epic("Memory & Persistence")
@allure.feature("Player knowledge")
@allure.story("Signal A tokens")
class TestApplyRevealedReply:
    @allure.title("{scenario}")
    @pytest.mark.parametrize(
        ("scenario", "tokens", "known"),
        [
            ("The 'self' token resolves to the speaker", ["self"], {_NPC_A}),
            ("A name resolves case-insensitively, ignoring padding", [" cassia "], {_NPC_B}),
            ("Every token of one reply is resolved", ["Self", "Cassia"], {_NPC_A, _NPC_B}),
            ("A same-story NPC outside the current scene is not leaked", ["Titus"], set()),
            ("Unknown and blank tokens are dropped", ["Nobody", " "], set()),
            ("A reply without revealed names changes nothing", [], set()),
        ],
    )
    def test_tokens(self, scenario, tokens, known):
        gs = _forum((_NPC_A, _MARCUS), (_NPC_B, _CASSIA), elsewhere=(_NPC_OTHER_SCENE, "Titus"))

        apply_revealed_reply(actor_reply(text="Hello.", revealed_names=tokens), _NPC_A, gs)

        assert gs.player.known_npcs == known

    @allure.title("'self' from a speaker who is not in the current scene is dropped")
    def test_absent_speaker(self):
        gs = _forum((_NPC_A, _MARCUS), elsewhere=(_NPC_OTHER_SCENE, "Titus"))

        apply_revealed_reply(actor_reply(text="Hello.", revealed_names=["self"]), _NPC_OTHER_SCENE, gs)

        assert gs.player.known_npcs == set()


@allure.epic("Memory & Persistence")
@allure.feature("Player knowledge")
@allure.story("Signal B scan")
class TestMarkPlayerTextIntroductions:
    @allure.title("{scenario}")
    @pytest.mark.parametrize(
        ("scenario", "name", "text", "is_known"),
        [
            ("A name matches case-insensitively as a whole word", _MARCUS, "I walk up to marcus", True),
            ("'Art' does not match inside 'Arthur'", "Art", "Arthur waves back", False),
            ("A Cyrillic name matches on Unicode word boundaries", "Луций", "иду к Луций", True),
            ("Empty input matches nobody", _MARCUS, "", False),
        ],
    )
    def test_scan(self, scenario, name, text, is_known):
        gs = _forum((_NPC_A, name))

        mark_player_text_introductions(text, gs)

        assert gs.player.known_npcs == ({_NPC_A} if is_known else set())

    @allure.title("A name that exists elsewhere but is not in the current scene is not matched")
    def test_scene_isolation(self):
        gs = _forum((_NPC_A, _MARCUS), elsewhere=(_NPC_OTHER_SCENE, _CASSIA))

        mark_player_text_introductions("I ask Cassia about the road", gs)

        assert gs.player.known_npcs == set()

    @allure.title("Already-known NPCs stay known")
    def test_keeps_already_known(self):
        gs = _forum((_NPC_A, _MARCUS), (_NPC_B, _CASSIA))
        gs.player.known_npcs.add(_NPC_B)

        mark_player_text_introductions("hail Marcus!", gs)

        assert gs.player.known_npcs == {_NPC_A, _NPC_B}

    @allure.title("An uninitialised SceneNPC stub without a UUID contributes nothing to the scan")
    def test_uninitialised_stub_ignored(self):
        gs = _forum((_NPC_A, _MARCUS))
        gs.current_scene = Scene(
            location_id=_FORUM,
            description="The Forum.",
            npcs_present=[SceneNPC(role="npc", uuid=_NPC_A), SceneNPC(role="beggar")],
        )

        mark_player_text_introductions("I look at the beggar", gs)

        assert gs.player.known_npcs == set()

    @allure.title("A game with no current scene matches nobody")
    def test_no_scene(self):
        gs = _forum((_NPC_A, _MARCUS))
        gs.current_scene = None

        mark_player_text_introductions("Marcus!", gs)

        assert gs.player.known_npcs == set()


@allure.epic("Memory & Persistence")
@allure.feature("Player knowledge")
@pytest.mark.asyncio
class TestDirectorAppliesSignals:
    """End-to-end: Director.act wires both signals into ``known_npcs``."""

    @allure.story("Signal B via Director")
    @allure.title("Typing an NPC's name adds that NPC's UUID to PlayerState.known_npcs (Signal B)")
    async def test_director_marks_player_known_via_text_scan(self):
        gs = make_game_state()
        setup_npc(gs, _NPC_A, name=_MARCUS, occupation="legionary")
        gs.current_scene = _scene_with(_NPC_A)

        director = make_director(
            game_state=gs,
            route_response={
                _ACTION_TYPE: "TALK",
                _TARGETS: [_MARCUS],
                _NEEDS_CLARIFICATION: False,
                _DELEGATE_TO: ["actor", "narrator"],
            },
        )
        director._actors[_NPC_A] = make_mock_actor("Ave.")

        await director.act("I greet Marcus")

        assert _NPC_A in gs.player.known_npcs

    @allure.story("Signal A via Director")
    @allure.title("An Actor reply with [REVEALED: self] adds the speaker's UUID to PlayerState.known_npcs")
    async def test_director_marks_player_known_via_revealed_self(self):
        gs = make_game_state()
        setup_npc(gs, _NPC_A, name=_MARCUS, occupation="legionary")
        gs.current_scene = _scene_with(_NPC_A)

        director = make_director(
            game_state=gs,
            route_response={
                _ACTION_TYPE: "TALK",
                _TARGETS: [_MARCUS],
                _NEEDS_CLARIFICATION: False,
                _DELEGATE_TO: ["actor", "narrator"],
            },
        )
        mock_actor = AsyncMock()
        mock_actor.execute = AsyncMock(
            return_value=actor_reply(text="I am Marcus.", revealed_names=["self"]),
        )
        director._actors[_NPC_A] = mock_actor

        await director.act("who are you, soldier?")

        assert _NPC_A in gs.player.known_npcs

    @allure.story("Signal A via Director")
    @allure.title("A revealed name pointing at another scene NPC adds that NPC's UUID as well")
    async def test_director_marks_other_npc_via_revealed_name(self):
        gs = make_game_state()
        setup_npc(gs, _NPC_A, name=_MARCUS, occupation="legionary")
        setup_npc(gs, _NPC_B, name=_CASSIA, occupation="innkeeper")
        gs.current_scene = _scene_with(_NPC_A, _NPC_B)

        director = make_director(
            game_state=gs,
            route_response={
                _ACTION_TYPE: "TALK",
                _TARGETS: [_MARCUS],
                _NEEDS_CLARIFICATION: False,
                _DELEGATE_TO: ["actor", "narrator"],
            },
        )
        marcus_actor = AsyncMock()
        marcus_actor.execute = AsyncMock(
            return_value=actor_reply(
                text="I am Marcus — that is Cassia, the innkeeper.",
                revealed_names=["self", "Cassia"],
            ),
        )
        director._actors[_NPC_A] = marcus_actor
        director._actors[_NPC_B] = make_mock_actor("")

        await director.act("who are you and who is she?")

        assert {_NPC_A, _NPC_B} <= gs.player.known_npcs

    @allure.story("Signal B via Director")
    @allure.title("A clarification turn does not add any scene-NPC UUIDs to known_npcs (Signal B is skipped)")
    async def test_clarification_turn_skips_signal_b(self):
        gs = make_game_state()
        setup_npc(gs, _NPC_A, name=_MARCUS, occupation="legionary")
        gs.current_scene = _scene_with(_NPC_A)

        director = make_director(
            game_state=gs,
            route_response={
                _NEEDS_CLARIFICATION: True,
                "clarification_question": "Which Marcus?",
            },
        )

        await director.act("I walk up to Marcus")

        assert gs.player.known_npcs == set()


@allure.epic("Combat & Action Resolution")
@allure.feature("NPC retaliation")
class TestRetaliationAppliesRevealedNames:
    """The retaliation path also consumes ``[REVEALED:]`` tokens.

    Guards against a silent regression that would drop the call to
    :func:`apply_revealed_reply` from the retaliation path — the
    same Actor helper that dialogue uses.
    """

    @allure.story("Retaliation introduces speaker")
    @allure.title("A retaliating NPC whose reply carries [REVEALED: self] adds its UUID to PlayerState.known_npcs")
    @pytest.mark.asyncio
    async def test_retaliation_reveal_populates_known_npcs(self):
        from cast.director.retaliation import RetaliationHandler
        from tests.test_director_retaliation import (
            _fixed_combat,
            _make_aggression_stub,
            _run_patched,
        )

        gs = make_game_state()
        npc = setup_npc(gs, _NPC_A, name=_MARCUS, occupation="legionary", mood="hostile")
        npc.hostility_level = 5
        mock_actor = AsyncMock()
        mock_actor.execute = AsyncMock(
            return_value=actor_reply(text="I am Marcus — stand down!", revealed_names=["self"]),
        )
        handler = RetaliationHandler(gs, {_NPC_A: mock_actor})

        entries = await _run_patched(
            _make_aggression_stub(True),
            handler.check_retaliation({_NPC_A: "neutral"}),
            combat_replacement=_fixed_combat,
        )

        assert len(entries) == 1
        assert _NPC_A in gs.player.known_npcs


_UUID = make_uuid("npc-1")


def _make_npc(
    name: str = "Tony",
    occupation: str = "watchman",
    short_descriptor: str = "an armed man",
) -> NPCCard:
    return _factories.make_npc(_UUID, name, occupation=occupation, short_descriptor=short_descriptor)


@allure.epic("Narrator & UI")
@allure.feature("Player knowledge gating")
class TestKnownNamesForPlayer:
    @allure.story("Unknown NPC")
    @allure.title("Unknown NPC with short_descriptor yields only the descriptor")
    def test_unknown_with_descriptor(self):
        gs = _factories.make_game_state()
        npc = _make_npc()
        assert npc.known_names_for_player(gs, role_fallback="guard") == ["an armed man"]

    @allure.story("Unknown NPC")
    @allure.title("Unknown NPC without a descriptor falls back to the SceneNPC role")
    def test_unknown_without_descriptor(self):
        gs = _factories.make_game_state()
        npc = _make_npc(short_descriptor="")
        assert npc.known_names_for_player(gs, role_fallback="stranger") == ["stranger"]

    @allure.story("Introduced NPC")
    @allure.title("Introduced NPC with occupation exposes the combined form plus the bare name and 'the occupation'")
    def test_introduced_with_occupation(self):
        gs = _factories.make_game_state()
        gs.player.known_npcs.add(_UUID)
        npc = _make_npc()
        names = npc.known_names_for_player(gs, role_fallback="guard")
        assert names == ["Tony (watchman)", "Tony", "the watchman"]

    @allure.story("Introduced NPC")
    @allure.title("Introduced NPC without an occupation returns only the name")
    def test_introduced_without_occupation(self):
        gs = _factories.make_game_state()
        gs.player.known_npcs.add(_UUID)
        npc = _make_npc(occupation="")
        assert npc.known_names_for_player(gs, role_fallback="guard") == ["Tony"]

    @allure.story("Unknown NPC")
    @allure.title("A whitespace-only short_descriptor is treated as missing and falls back to the role")
    def test_whitespace_descriptor_falls_back(self):
        gs = _factories.make_game_state()
        npc = _make_npc(short_descriptor="   ")
        assert npc.known_names_for_player(gs, role_fallback="stranger") == ["stranger"]
