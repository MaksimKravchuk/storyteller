"""Shared builders for ``cast/`` agent tests: narrator, plan executor, routes, item generator, rolls."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from cast.director import (
    dialogue as director_dialogue,
    events as director_events,
    execution as director_execution,
    retaliation as director_retaliation,
)
from cast.npc import dice as npc_dice, ticker as npc_ticker, turn as npc_turn
from cast.performers import item_generator as ig_mod, narrator as narrator_mod
from knowledge import memory as memory_mod
from models import game_state as gs_mod, npc_card as npc_card_mod, scene as scene_mod
from tests import director_helpers
from tests._factories import make_game_state, make_mock_llm_client
from timeline.event_manager import EventManager

MemoryManager = memory_mod.MemoryManager
Narrator = narrator_mod.Narrator
Scene = scene_mod.Scene
make_uuid = director_helpers.make_uuid


class CapturingPerformer:
    """Minimal performer stub that records ``set_context`` kwargs for assertions."""

    def __init__(self) -> None:
        self.kwargs: dict[str, str] = {}

    def set_context(self, **kwargs: str) -> None:
        self.kwargs.update(kwargs)


def make_narrator(body: str = "Narrated text.") -> Narrator:
    """Build a real English ``Narrator`` over a mock LLM that answers ``body``."""
    return Narrator(llm_client=make_mock_llm_client(body), language="English")


def last_user_message(narrator: Narrator) -> str:
    """Return the body of the last message the narrator sent to its mocked LLM."""
    send_message: Any = narrator.llm_client.send_message
    messages = send_message.call_args.kwargs["messages"]
    return messages[-1].body


def make_forum_state() -> gs_mod.GameState:
    """Rome ``GameState`` in the Forum with one guard (``npc-1``), a fountain and an ambient smell."""
    scene = Scene(
        location_id=make_uuid("forum"),
        description="The bustling Roman Forum.",
        npcs_present=[scene_mod.SceneNPC(role="guard", uuid=make_uuid("npc-1"))],
        points_of_interest=[scene_mod.PointOfInterest(names=["fountain"])],
        ambient_description="The air smells of roasted nuts.",
    )
    return make_game_state(current_scene=scene)


def _register_actor(gs: gs_mod.GameState, npc_uuid: Any, name: str, occupation: str) -> npc_card_mod.NPCCard:
    npc = director_helpers.setup_npc(gs, npc_uuid, name=name, occupation=occupation)
    gs.knowledge_graph.register_actor_node(npc_uuid, label=f"{name} ({occupation})")
    return npc


def seat_graph_actors(
    *members: tuple[Any, str, str],
    seated: bool = True,
    stubs: tuple[scene_mod.SceneNPC, ...] = (),
) -> tuple[gs_mod.GameState, list[npc_card_mod.NPCCard]]:
    """Register ``(uuid, name, occupation)`` NPCs as graph actors and, if ``seated``, seat them in the Forum."""
    gs = director_helpers.make_game_state()
    npcs = [_register_actor(gs, *member) for member in members]
    if seated:
        seats = [scene_mod.SceneNPC(role=npc.occupation, uuid=npc.uuid) for npc in npcs]
        seats.extend(stubs)
        gs.current_scene = Scene(location_id=make_uuid("forum"), description="The Forum.", npcs_present=seats)
    return gs, npcs


def assert_markers(text: str, present: Iterable[str] = (), absent: Iterable[str] = ()) -> None:
    """Assert every ``present`` marker occurs in ``text`` and no ``absent`` marker does."""
    for marker in present:
        assert marker in text, marker
    for missing in absent:
        assert missing not in text, missing


def aggressive_route(target: str) -> Any:
    """Typed router plan for an aggressive INTERACT turn against ``target``."""
    return director_helpers.route_plan(
        "INTERACT", targets=(target,), is_aggressive=True, delegate=("actor", "narrator")
    )


def stub_item_generator(response: Any) -> ig_mod.ItemGenerator:
    """Build a real ``ItemGenerator`` whose LLM JSON call returns ``response``."""
    gen: Any = ig_mod.ItemGenerator(llm_client=MagicMock())
    gen._send_json = AsyncMock(return_value=response)
    return gen


def memory_manager_with_stub_llm(graph: Any, summary: str = "unused summary") -> MemoryManager:
    """Build a real ``MemoryManager`` over ``graph`` whose summariser LLM answers ``summary``."""
    return MemoryManager(graph=graph, llm_client=make_mock_llm_client(summary))


def contest_roll(
    outcome: npc_dice.ContestOutcome,
    contest_type: npc_dice.ContestType = npc_dice.ContestType.COMBAT,
    rolls: tuple[int, int] = (10, 5),
) -> npc_dice.ContestRoll:
    """Build a ``ContestRoll`` with zero bonuses and the given ``(actor, target)`` rolls."""
    actor_roll, target_roll = rolls
    return npc_dice.ContestRoll(
        contest_type=contest_type,
        outcome=outcome,
        actor_roll=actor_roll,
        target_roll=target_roll,
        actor_bonus=0,
        target_bonus=0,
    )


def build_plan_executor(
    gs: gs_mod.GameState,
    *,
    actors: dict[Any, Any] | None = None,
    memory_manager: Any = None,
    **agents: Any,
) -> director_execution.PlanExecutor:
    """Wire a real ``PlanExecutor`` over ``gs`` with mock agents; ``agents`` override the defaults.

    Defaults: narrator answers ``"Narrated."``, scene builder returns an empty Forum scene, the NPC
    generator returns no cards, and the memory manager is an uninitialised stand-in.
    """
    mem_mgr = memory_manager or MemoryManager.__new__(MemoryManager)
    event_mgr = EventManager(game_state=gs, knowledge_graph=gs.knowledge_graph)
    actors_by_uuid = {} if actors is None else actors
    cast_kwargs: dict[str, Any] = {
        "narrator": director_helpers.make_mock_agent("Narrated."),
        "scene_builder": director_helpers.make_mock_agent(
            Scene(location_id=make_uuid("forum"), description="The bustling Forum."),
        ),
        "npc_generator": director_helpers.make_mock_agent([]),
        "data_miner": AsyncMock(),
        "item_generator": None,
        "register_npc_fn": MagicMock(),
        **agents,
    }
    return director_execution.PlanExecutor(
        game_state=gs,
        events=director_events.EventProcessor(gs, event_mgr, mem_mgr),
        event_manager=event_mgr,
        dialogue=director_dialogue.DialogueHandler(gs, actors_by_uuid, mem_mgr),
        retaliation=director_retaliation.RetaliationHandler(gs, actors_by_uuid),
        npc_turns=npc_turn.NPCTurnResolver(gs, actors_by_uuid),
        npc_ticker=npc_ticker.NPCTicker(gs),
        memory_manager=mem_mgr,
        **cast_kwargs,
    )
