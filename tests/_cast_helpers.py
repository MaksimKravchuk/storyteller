"""Shared builders for ``cast/`` agent tests: narrator, turn stage, routes, item generator, rolls."""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any
from unittest.mock import AsyncMock, MagicMock

from cast.director import (
    decide as director_decide,
)
from cast.director import (
    dialogue as director_dialogue,
)
from cast.director import (
    director as director_mod,
)
from cast.director import (
    events as director_events,
)
from cast.director import (
    retaliation as director_retaliation,
)
from cast.director import (
    routing as director_routing,
)
from cast.director import (
    stage as stage_mod,
)
from cast.npc import background_tick
from cast.npc import dice as npc_dice
from cast.npc import ticker as npc_ticker
from cast.npc import turn as npc_turn
from cast.performers import narrator as narrator_mod
from cast.performers import world_reactor as wr_mod
from cast.schemas import turn_outputs
from knowledge import memory as memory_mod
from models import game_state as gs_mod
from models import npc_card as npc_card_mod
from models import scene as scene_mod
from tests import _factories, director_helpers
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
    return Narrator(llm_client=_factories.make_mock_llm_client(body), language="English")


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
    return _factories.make_game_state(current_scene=scene)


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


def stub_world_reactor(*effects: Any) -> wr_mod.WorldReactor:
    """Build a real ``WorldReactor`` whose LLM JSON call answers ``effects`` in order (a single one: every call)."""
    reactor: Any = wr_mod.WorldReactor(llm_client=MagicMock())
    if len(effects) == 1:
        reactor._send_json = AsyncMock(return_value=effects[0])
    else:
        reactor._send_json = AsyncMock(side_effect=list(effects))
    return reactor


def memory_manager_with_stub_llm(graph: Any, summary: str = "unused summary") -> MemoryManager:
    """Build a real ``MemoryManager`` over ``graph`` whose summariser LLM answers ``summary``."""
    return MemoryManager(graph=graph, llm_client=_factories.make_mock_llm_client(summary))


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


_PERFORMER_FIELDS = frozenset(
    (
        "scene_builder",
        "narrator",
        "npc_generator",
        "item_generator",
        "data_miner",
        "world_reactor",
        "world_chronicler",
        "anachronism_classifier",
    ),
)


def build_stage(
    gs: gs_mod.GameState,
    *,
    actors: dict[Any, Any] | None = None,
    memory_manager: Any = None,
    **agents: Any,
) -> stage_mod.Stage:
    """Wire a real turn ``Stage`` over ``gs`` with mock performers; ``agents`` override the defaults.

    Defaults: narrator answers ``"Narrated."``, scene builder returns an empty Forum scene, the NPC
    generator returns no cards, and the memory manager is an uninitialised stand-in.
    ``register_npc_fn`` overrides the NPC registrar (a ``MagicMock`` by default).
    """
    mem_mgr = memory_manager or MemoryManager.__new__(MemoryManager)
    event_mgr = EventManager(game_state=gs, knowledge_graph=gs.knowledge_graph)
    actors_by_uuid = {} if actors is None else actors
    register_npc = agents.pop("register_npc_fn", MagicMock())
    performers: dict[str, Any] = {
        "narrator": director_helpers.make_mock_agent("Narrated."),
        "scene_builder": director_helpers.make_mock_agent(
            Scene(location_id=make_uuid("forum"), description="The bustling Forum."),
        ),
        "npc_generator": director_helpers.make_mock_agent([]),
        "data_miner": AsyncMock(),
        "item_generator": None,
        **agents,
    }
    assert set(performers) <= _PERFORMER_FIELDS, set(performers) - _PERFORMER_FIELDS
    return stage_mod.Stage(
        game_state=gs,
        cast=stage_mod.Performers(**performers),
        events=director_events.EventProcessor(gs, event_mgr, mem_mgr),
        event_manager=event_mgr,
        memory_manager=mem_mgr,
        router=director_routing.ActionRouter(gs, AsyncMock(), "{player_action}"),
        dialogue=director_dialogue.DialogueHandler(gs, actors_by_uuid, mem_mgr),
        retaliation=director_retaliation.RetaliationHandler(gs, actors_by_uuid),
        npc_turns=npc_turn.NPCTurnResolver(gs, actors_by_uuid),
        npc_ticker=npc_ticker.NPCTicker(gs),
        background_ticker=background_tick.NPCBackgroundTicker(gs, mem_mgr),
        register_npc=register_npc,
    )


def make_turn(stage: stage_mod.Stage, plan: Any, player_action: str, **fields: Any) -> stage_mod.Turn:
    """Build the post-Decide ``Turn`` for ``plan`` (scene-entry mode computed as Decide does)."""
    gs = stage.game_state
    is_opening = bool(fields.pop("is_opening", False))
    return stage_mod.Turn(
        plan=plan,
        player_action=player_action,
        is_scene_entry=director_decide.is_scene_entry_turn(plan, gs, is_opening=is_opening),
        raw_outputs=turn_outputs.TurnOutputs(intent=getattr(plan, "intent", None)),
        is_opening=is_opening,
        time_of_day_before=fields.pop("time_of_day_before", gs.game_time),
        **fields,
    )


async def run_turn(stage: stage_mod.Stage, plan: Any, player_action: str, **fields: Any) -> str:
    """Play ``plan`` through SceneEntry/InSceneTurn → Narrator → Reflect (Decide's clock tick skipped)."""
    return await director_mod.perform_turn(stage, make_turn(stage, plan, player_action, **fields))
