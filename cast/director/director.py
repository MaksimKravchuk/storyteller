"""Director — central orchestrator of the text quest engine.

Every turn runs ``Decide → SceneEntry | InSceneTurn → Narrator → Reflect``.
"""

from __future__ import annotations

from typing import Any
from uuid import UUID

from cast.director import (
    context as director_context,
)
from cast.director import decide as decide_mod
from cast.director import (
    dialogue as director_dialogue,
)
from cast.director import (
    events as director_events,
)
from cast.director import in_scene, scene_entry
from cast.director import reflect as reflect_mod
from cast.director import (
    retaliation as director_retaliation,
)
from cast.director import (
    routing as director_routing,
)
from cast.director import (
    stage as stage_mod,
)
from cast.npc import background_tick as npc_background_tick
from cast.npc import ticker as npc_ticker
from cast.npc import turn as npc_turn
from cast.performers import actor as actor_mod
from cast.performers import base as base_performer_class
from knowledge import memory as memory_mod
from knowledge import query as query_mod
from llm import turn_stream
from models import game_state as gs_mod
from prompts import director_prompts
from timeline import event_manager as event_manager_mod


async def perform_turn(stage: stage_mod.Stage, turn: stage_mod.Turn) -> str:
    """Play a decided turn: set or play the scene, stream the narration, then reflect.

    Reflect runs after the Narrator so slow bookkeeping never delays the prose;
    the caller persists the state once this returns.
    """
    if turn.is_scene_entry:
        await scene_entry.enter_scene(stage, turn)
    else:
        await in_scene.play_in_scene(stage, turn)
    gs = stage.game_state
    director_context.append_player_event_log(gs.player, turn.raw_outputs)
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
    await reflect_mod.reflect(stage, turn)
    return narrated


class Director(base_performer_class.BasePerformer):
    """Central orchestrator: decide the action, set or play the scene, narrate, reflect."""

    def __init__(
        self,
        *,
        llm_client: Any,
        game_state: gs_mod.GameState,
        event_manager: event_manager_mod.EventManager,
        memory_manager: memory_mod.MemoryManager,
        scene_builder: Any,
        narrator: Any,
        npc_generator: Any,
        data_miner: Any,
        item_generator: Any,
        world_reactor: Any | None = None,
        world_chronicler: Any | None = None,
        anachronism_classifier: Any | None = None,
        actors: dict[UUID, Any] | None = None,
        language: str = "English",
    ):
        prompts = director_prompts.get_director_prompts(language)
        super().__init__(
            llm_client=llm_client,
            system_prompt_template=prompts.system,
        )
        self._game_state = game_state
        self._actors: dict[UUID, Any] = dict(actors or {})
        self._language = language
        self.set_context(language=language)

        self._ctx = director_context.ContextFormatter(game_state)
        self._router = director_routing.ActionRouter(game_state, self._send_tool, prompts.action_routing)
        self._dialogue = director_dialogue.DialogueHandler(game_state, self._actors, memory_manager)
        self._stage = stage_mod.Stage(
            game_state=game_state,
            cast=stage_mod.Performers(
                scene_builder=scene_builder,
                narrator=narrator,
                npc_generator=npc_generator,
                item_generator=item_generator,
                data_miner=data_miner,
                world_reactor=world_reactor,
                world_chronicler=world_chronicler,
                anachronism_classifier=anachronism_classifier,
            ),
            events=director_events.EventProcessor(game_state, event_manager, memory_manager),
            event_manager=event_manager,
            memory_manager=memory_manager,
            router=self._router,
            dialogue=self._dialogue,
            retaliation=director_retaliation.RetaliationHandler(game_state, self._actors),
            npc_turns=npc_turn.NPCTurnResolver(game_state, self._actors),
            npc_ticker=npc_ticker.NPCTicker(game_state),
            background_ticker=npc_background_tick.NPCBackgroundTicker(game_state, memory_manager),
            register_npc=self._register_new_npc,
            language=language,
        )

    async def act(self, input_data: str, context: dict[str, Any] | None = None) -> str:
        """Process a player action and return the narrated response.

        ``context['opening']`` marks the synthetic opening turn (fixed plan, scene entry, no Actor);
        ``context['moderate_input']`` is the inbound moderation check, run alongside routing.
        """
        self._ctx.sync_context(self)
        turn_context = context or {}
        decision = await decide_mod.decide(
            self._stage,
            input_data,
            is_opening=bool(turn_context.get("opening")),
            moderate=turn_context.get("moderate_input"),
        )
        if isinstance(decision, str):
            return decision
        narrated = await perform_turn(self._stage, decision)
        self._ctx.append_turn_logs(input_data, narrated, decision.plan.action_type)
        return narrated

    def register_actor(self, npc_uuid: UUID, actor: Any) -> None:
        """Register an Actor agent for an NPC."""
        self._actors[npc_uuid] = actor

    def _register_new_npc(self, npc: Any) -> None:
        """Register a new NPC in the game state and create an Actor."""
        self._game_state.npcs[npc.uuid] = npc

        locations = self._game_state.locations
        if npc.location_id and npc.location_id in locations:
            locations[npc.location_id].add_npc(npc.uuid)

        # Graph node needed for WITNESSED edges to personal-memory nodes.
        self._game_state.knowledge_graph.register_actor_node(
            npc.uuid,
            label=f"{npc.name} ({npc.occupation})",
        )

        actor = actor_mod.Actor(
            llm_client=self.llm_client,
            npc=npc,
            knowledge_query=query_mod.KnowledgeQueryEngine(self._game_state.knowledge_graph),
            language=self._language,
        )
        self.register_actor(npc.uuid, actor)
