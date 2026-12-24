"""What every turn phase works with: the stage (game state + cast) and the turn in flight.

The turn cycle is ``Decide → SceneEntry | InSceneTurn → Narrator → Reflect``
(:mod:`cast.director.decide`, :mod:`cast.director.scene_entry`,
:mod:`cast.director.in_scene`, :mod:`cast.director.reflect`).
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from cast.director import dialogue as dialogue_mod
from cast.director import events as events_mod
from cast.director import retaliation as retaliation_mod
from cast.director import routing
from cast.npc import background_tick, ticker
from cast.schemas import responses, turn_outputs
from models import game_state as game_state_mod
from models import scene as scene_mod
from models import scene_action_log
from timeline import event as event_mod
from timeline import event_manager as event_manager_mod


@dataclass
class Performers:
    """The LLM performers a turn may call; ``None`` marks an optional one that is not wired."""

    scene_builder: Any
    narrator: Any
    npc_generator: Any
    item_generator: Any
    data_miner: Any
    world_reactor: Any | None = None
    world_chronicler: Any | None = None
    anachronism_classifier: Any | None = None


@dataclass
class Stage:
    """The game state plus every collaborator the turn phases share."""

    game_state: game_state_mod.GameState
    cast: Performers
    events: events_mod.EventProcessor
    event_manager: event_manager_mod.EventManager
    memory_manager: Any
    router: routing.ActionRouter
    dialogue: dialogue_mod.DialogueHandler
    retaliation: retaliation_mod.RetaliationHandler
    npc_turns: Any
    npc_ticker: ticker.NPCTicker
    background_ticker: background_tick.NPCBackgroundTicker
    register_npc: Callable[[Any], None]
    language: str = "English"


@dataclass
class Turn:
    """One player turn after Decide: the plan, its time tick results and what later phases record."""

    plan: Any
    player_action: str
    is_scene_entry: bool
    raw_outputs: turn_outputs.TurnOutputs
    completed_events: list[event_mod.GameEvent] = field(default_factory=list)
    anachronism: responses.AnachronismAssessment | None = None
    is_opening: bool = False
    # Time-of-day before the clock advanced, so the ticker seats residents whose shift just began.
    time_of_day_before: str | None = None
    outgoing_scene: scene_mod.Scene | None = None
    outgoing_log: list[scene_action_log.SceneActionEntry] = field(default_factory=list)
    chronicled: bool = False
