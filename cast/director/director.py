"""Director — central orchestrator of the text quest engine.

Every turn runs ``Decide → SceneEntry | InSceneTurn → Narrator → Reflect``.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from cast.director.context import append_player_event_log, append_turn_logs, build_context_vars
from cast.director.decide import decide
from cast.director.dialogue import DialogueHandler
from cast.director.in_scene import play_in_scene, react_to_objects
from cast.director.reflect import reflect
from cast.director.retaliation import RetaliationHandler
from cast.director.routing import ActionRouter
from cast.director.scene_entry import enter_scene
from cast.director.stage import Performers, Stage, Turn
from cast.npc.background_tick import NPCBackgroundTicker
from cast.npc.ticker import NPCTicker
from cast.npc.turn import NPCTurnResolver
from cast.performers.actor import Actor
from cast.performers.anachronism import AnachronismClassifier
from cast.performers.base import BasePerformer
from cast.performers.item_generator import ItemGenerator
from cast.performers.narrator import Narrator
from cast.performers.npc_generator import NPCGenerator
from cast.performers.scene_builder import SceneBuilder
from cast.performers.world_chronicler import WorldChronicler
from cast.performers.world_reactor import WorldReactor
from knowledge.memory import MemoryManager
from knowledge.query import KnowledgeQueryEngine
from llm import turn_stream
from llm.base_client import BaseLLMClient
from models.game_state import GameState
from models.npc_card import NPCCard
from prompts.director_prompts import get_director_prompts
from timeline.event_manager import EventManager


async def perform_turn(stage: Stage, turn: Turn) -> str:
    """Play a decided turn: set or play the scene, stream the narration, then reflect.

    Reflect runs after the Narrator so slow bookkeeping never delays the prose;
    the caller persists the state once this returns.
    """
    if turn.is_scene_entry:
        if turn.departure_targets:
            await react_to_objects(stage, turn, turn.departure_targets)
        await enter_scene(stage, turn)
    else:
        await play_in_scene(stage, turn)
    gs = stage.game_state
    append_player_event_log(gs.player, turn.raw_outputs)
    narrated: str = await stage.cast.narrator.execute(
        input_data=turn.raw_outputs,
        context={
            "player_action": turn.player_action,
            "game_state": gs,
            "scene_history": gs.scene_conversation_log[-5:],
            "stream_live": True,
        },
    )
    await turn_stream.flush()
    await reflect(stage, turn)
    return narrated


class Director(BasePerformer):
    """Central orchestrator: decide the action, set or play the scene, narrate, reflect."""

    def __init__(
        self,
        *,
        llm_client: BaseLLMClient,
        game_state: GameState,
        event_manager: EventManager,
        memory_manager: MemoryManager,
        scene_builder: SceneBuilder,
        narrator: Narrator,
        npc_generator: NPCGenerator,
        item_generator: ItemGenerator,
        world_reactor: WorldReactor | None = None,
        world_chronicler: WorldChronicler | None = None,
        anachronism_classifier: AnachronismClassifier | None = None,
        language: str = "English",
    ):
        prompts = get_director_prompts(language)
        super().__init__(llm_client=llm_client, system_prompt_template=prompts.system)
        self._game_state = game_state
        self._actors: dict[UUID, Actor] = {}
        self._language = language
        self.set_context(language=language)

        self._router = ActionRouter(game_state, self._send_tool, prompts.action_routing)
        self._dialogue = DialogueHandler(game_state, self._actors, memory_manager)
        self._stage = Stage(
            game_state=game_state,
            cast=Performers(
                scene_builder=scene_builder,
                narrator=narrator,
                npc_generator=npc_generator,
                item_generator=item_generator,
                world_reactor=world_reactor,
                world_chronicler=world_chronicler,
                anachronism_classifier=anachronism_classifier,
            ),
            event_manager=event_manager,
            memory_manager=memory_manager,
            router=self._router,
            dialogue=self._dialogue,
            retaliation=RetaliationHandler(game_state, self._actors),
            npc_turns=NPCTurnResolver(game_state, self._actors),
            npc_ticker=NPCTicker(game_state),
            background_ticker=NPCBackgroundTicker(game_state, memory_manager),
            register_npc=self._register_new_npc,
            language=language,
        )

    async def act(self, input_data: str, context: dict[str, Any] | None = None) -> str:
        """Process a player action and return the narrated response.

        ``context['opening']`` marks the synthetic opening turn (fixed plan, scene entry, no Actor);
        ``context['moderate_input']`` is the inbound moderation check, run alongside routing.
        """
        self.set_context(**build_context_vars(self._game_state))
        turn_context = context or {}
        decision = await decide(
            self._stage,
            input_data,
            is_opening=bool(turn_context.get("opening")),
            moderate=turn_context.get("moderate_input"),
        )
        if isinstance(decision, str):
            return decision
        narrated = await perform_turn(self._stage, decision)
        append_turn_logs(self._game_state, input_data, narrated, decision.plan.action_type)
        return narrated

    def register_actor(self, npc_uuid: UUID, actor: Actor) -> None:
        """Register an Actor agent for an NPC."""
        self._actors[npc_uuid] = actor

    def _register_new_npc(self, npc: NPCCard) -> None:
        """Register a new NPC in the game state and create an Actor."""
        gs = self._game_state
        gs.npcs[npc.uuid] = npc
        location = gs.locations.get(npc.location_id) if npc.location_id else None
        if location is not None:
            location.add_npc(npc.uuid)
        # Graph node needed for WITNESSED edges to personal-memory nodes.
        gs.knowledge_graph.register_actor_node(npc.uuid, label=f"{npc.name} ({npc.occupation})")
        self.register_actor(
            npc.uuid,
            Actor(
                llm_client=self.llm_client,
                npc=npc,
                knowledge_query=KnowledgeQueryEngine(gs.knowledge_graph),
                language=self._language,
            ),
        )
