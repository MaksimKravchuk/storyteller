"""What every turn phase works with: the stage (game state + cast) and the turn in flight."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass, field

from cast.director.dialogue import DialogueHandler
from cast.director.retaliation import RetaliationHandler
from cast.director.routing import ActionRouter
from cast.npc.background_tick import NPCBackgroundTicker
from cast.npc.ticker import NPCTicker
from cast.npc.turn import NPCTurnResolver
from cast.performers.item_generator import ItemGenerator
from cast.performers.narrator import Narrator
from cast.performers.npc_generator import NPCGenerator
from cast.performers.scene_builder import SceneBuilder
from cast.performers.world_chronicler import WorldChronicler
from cast.performers.world_reactor import WorldReactor
from cast.schemas.action_plan import ActionPlan
from cast.schemas.turn_outputs import TurnOutputs
from knowledge.memory import MemoryManager
from models.game_state import GameState
from models.npc_card import NPCCard
from models.scene import Scene
from models.scene_action_log import SceneActionEntry
from timeline.event import GameEvent
from timeline.event_manager import EventManager


@dataclass
class Performers:
    """The LLM performers a turn may call; ``None`` marks an optional one that is not wired."""

    scene_builder: SceneBuilder
    narrator: Narrator
    npc_generator: NPCGenerator
    item_generator: ItemGenerator
    world_reactor: WorldReactor | None = None
    world_chronicler: WorldChronicler | None = None


@dataclass
class Stage:
    """The game state plus every collaborator the turn phases share."""

    game_state: GameState
    cast: Performers
    event_manager: EventManager
    memory_manager: MemoryManager
    router: ActionRouter
    dialogue: DialogueHandler
    retaliation: RetaliationHandler
    npc_turns: NPCTurnResolver
    npc_ticker: NPCTicker
    background_ticker: NPCBackgroundTicker
    register_npc: Callable[[NPCCard], None]
    language: str = "English"


@dataclass
class Turn:
    """One player turn after Decide: the plan, its time tick results and what later phases record."""

    plan: ActionPlan
    player_action: str
    is_scene_entry: bool
    raw_outputs: TurnOutputs
    completed_events: list[GameEvent] = field(default_factory=list[GameEvent])
    # Time-of-day before the clock advanced, so the ticker seats residents whose shift just began.
    time_of_day_before: str | None = None
    # Server-resolved gesture target, kept out of the action text and prompts.
    selected_item_id: str | None = None
    # INTERACT targets at the origin, kept separate from people to meet at the destination.
    departure_targets: list[str] = field(default_factory=list[str])
    outgoing_scene: Scene | None = None
    outgoing_log: list[SceneActionEntry] = field(default_factory=list[SceneActionEntry])
    chronicled: bool = False

    @property
    def observed_action(self) -> str:
        observed = self.plan.observable_action
        return self.player_action if observed is None else observed.strip()
