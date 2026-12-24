"""Test that scene swap consolidates the scene action log into long-term memory."""

from __future__ import annotations

from unittest.mock import AsyncMock

import allure
import pytest

from cast.scene import log as scene_log
from knowledge.memory import MemoryManager
from models import scene as scene_mod
from models import scene_action_log as scene_action_log_mod
from models.game_state import GameState
from models.npc_card import NPCCard
from tests._factories import make_game_state
from tests._uuid_helpers import make_uuid

ActorKind = scene_action_log_mod.ActorKind
SceneActionEntry = scene_action_log_mod.SceneActionEntry
Scene = scene_mod.Scene
SceneNPC = scene_mod.SceneNPC

_NPC_UUID = make_uuid("npc-marcus")
_OLD_LOC = make_uuid("loc-old")

pytestmark = [
    allure.epic("NPC short-term memory"),
    allure.feature("Scene swap hook"),
    pytest.mark.asyncio,
    allure.story("Scene swap"),
]


def _make_gs_with_outgoing_scene() -> GameState:
    gs = make_game_state()
    marcus = NPCCard(name="Marcus", occupation="guard")
    marcus.uuid = _NPC_UUID
    gs.npcs[_NPC_UUID] = marcus
    gs.current_scene = Scene(
        location_id=_OLD_LOC,
        description="The old marketplace.",
        npcs_present=[SceneNPC(role="guard", uuid=_NPC_UUID)],
    )
    gs.scene_action_log.append(
        SceneActionEntry(
            actor_kind=ActorKind.PLAYER,
            actor_uuid=gs.player.uuid,
            actor_name="Player",
            action_type="TALK",
            description="I bid Marcus farewell.",
            game_clock=1.0,
        ),
    )
    gs.scene_action_log.append(
        SceneActionEntry(
            actor_kind=ActorKind.NPC,
            actor_uuid=_NPC_UUID,
            actor_name="Marcus",
            action_type="ATTACK",
            description="Marcus draws steel.",
            game_clock=1.5,
            significant=True,
        ),
    )
    return gs


def _make_state() -> tuple[GameState, AsyncMock]:
    return _make_gs_with_outgoing_scene(), AsyncMock(spec=MemoryManager)


@allure.title("Outgoing scene's action log is handed to scene_consolidation.consolidate_scene")
async def test_consolidate_called_on_outgoing_scene(monkeypatch) -> None:
    gs, memory_manager = _make_state()
    consolidate_spy = AsyncMock(return_value=None)
    monkeypatch.setattr("knowledge.scene_consolidation.consolidate_scene", consolidate_spy)

    outgoing_scene = gs.current_scene
    outgoing_log = list(gs.scene_action_log)

    await scene_log.consolidate_outgoing_scene(memory_manager, gs, outgoing_scene)

    consolidate_spy.assert_awaited_once()
    await_args = consolidate_spy.await_args
    assert await_args is not None
    passed_manager, passed_request = await_args.args
    assert passed_manager is memory_manager
    assert passed_request.entries == outgoing_log
    assert passed_request.present_npc_uuids == [_NPC_UUID]
    assert passed_request.location_id == _OLD_LOC
    assert passed_request.player_subject_id == gs.player.uuid


@allure.title("Empty outgoing log is a no-op — consolidate_scene is not called")
async def test_empty_log_skips_consolidation(monkeypatch) -> None:
    gs, memory_manager = _make_state()
    consolidate_spy = AsyncMock(return_value=None)
    monkeypatch.setattr("knowledge.scene_consolidation.consolidate_scene", consolidate_spy)
    gs.scene_action_log.clear()

    await scene_log.consolidate_outgoing_scene(memory_manager, gs, gs.current_scene)

    consolidate_spy.assert_not_awaited()


@allure.title("None outgoing scene (first turn) is a no-op")
async def test_none_outgoing_scene_skips_consolidation(monkeypatch) -> None:
    gs, memory_manager = _make_state()
    consolidate_spy = AsyncMock(return_value=None)
    monkeypatch.setattr("knowledge.scene_consolidation.consolidate_scene", consolidate_spy)

    await scene_log.consolidate_outgoing_scene(memory_manager, gs, None)

    consolidate_spy.assert_not_awaited()


@allure.title("Outgoing scene swap forwards the player's visible appearance to the consolidator")
async def test_player_appearance_forwarded_when_set(monkeypatch) -> None:
    gs, memory_manager = _make_state()
    gs.player.appearance = "190 cm Slav in dark furs"
    consolidate_spy = AsyncMock(return_value=None)
    monkeypatch.setattr("knowledge.scene_consolidation.consolidate_scene", consolidate_spy)

    await scene_log.consolidate_outgoing_scene(memory_manager, gs, gs.current_scene)

    await_args = consolidate_spy.await_args
    assert await_args is not None
    request = await_args.args[1]
    assert request.player_appearance == "190 cm Slav in dark furs"


@allure.title("Unremarkable appearance is normalised to None so the summariser falls back to the bare form")
async def test_unremarkable_appearance_passes_none(monkeypatch) -> None:
    gs, memory_manager = _make_state()
    # gs.player.appearance defaults to "" → format_player_appearance returns "unremarkable".
    consolidate_spy = AsyncMock(return_value=None)
    monkeypatch.setattr("knowledge.scene_consolidation.consolidate_scene", consolidate_spy)

    await scene_log.consolidate_outgoing_scene(memory_manager, gs, gs.current_scene)

    await_args = consolidate_spy.await_args
    assert await_args is not None
    request = await_args.args[1]
    assert request.player_appearance is None


@allure.title("A retired-scene snapshot is consolidated instead of the live (new-scene) log")
async def test_snapshot_entries_win_over_live_log(monkeypatch) -> None:
    gs, memory_manager = _make_state()
    consolidate_spy = AsyncMock(return_value=None)
    monkeypatch.setattr("knowledge.scene_consolidation.consolidate_scene", consolidate_spy)
    snapshot = list(gs.scene_action_log)
    gs.scene_action_log = []

    await scene_log.consolidate_outgoing_scene(memory_manager, gs, gs.current_scene, entries=snapshot)

    await_args = consolidate_spy.await_args
    assert await_args is not None
    assert await_args.args[1].entries == snapshot
