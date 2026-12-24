"""Factory helpers that wire LLM clients and the Director agent."""

from __future__ import annotations

import typing

from cast.director import director as director_mod
from cast.performers import (
    anachronism as anachronism_mod,
)
from cast.performers import (
    data_miner as data_miner_mod,
)
from cast.performers import (
    item_generator as item_gen_mod,
)
from cast.performers import (
    narrator as narrator_mod,
)
from cast.performers import (
    npc_generator as npc_gen_mod,
)
from cast.performers import (
    scene_builder as scene_builder_mod,
)
from cast.performers import (
    world_chronicler as world_chronicler_mod,
)
from cast.performers import (
    world_reactor as world_reactor_mod,
)
from defaults.models import ModelConfig
from knowledge import memory as memory_mod
from llm.factory import create_llm_client
from models import game_state as gs_mod
from timeline import event_manager as event_manager_mod


class LLMClients(typing.NamedTuple):
    """LLM clients for the engine roles."""

    director: typing.Any
    agent: typing.Any
    narrator: typing.Any


def create_llm_clients(
    director_model: ModelConfig,
    agent_model: ModelConfig,
    narrator_model: ModelConfig,
    api_keys: dict[str, str | None],
) -> LLMClients:
    """Create LLM clients for director, agent, and narrator roles."""
    models = (director_model, agent_model, narrator_model)
    # Field order of LLMClients: director, agent, narrator.
    return LLMClients._make(_client_for(model, api_keys) for model in models)


def _client_for(model: ModelConfig, api_keys: dict[str, str | None]) -> typing.Any:
    """Build one role's client with its provider's key."""
    return create_llm_client(model, api_key=api_keys.get(model.provider))


def wire_director(
    clients: LLMClients,
    game_state: gs_mod.GameState,
    event_manager: event_manager_mod.EventManager,
    language: str,
    data_miner: data_miner_mod.DataMiner,
) -> director_mod.Director:
    """Create the Director with all its agent dependencies.

    ``data_miner`` comes from the caller so fresh and restored games share one search provider (ADR-0007).
    """
    return director_mod.Director(
        llm_client=clients.director,
        game_state=game_state,
        event_manager=event_manager,
        memory_manager=memory_mod.MemoryManager(
            graph=game_state.knowledge_graph,
            llm_client=clients.agent,
        ),
        scene_builder=scene_builder_mod.SceneBuilder(llm_client=clients.agent, language=language),
        narrator=narrator_mod.Narrator(llm_client=clients.narrator, language=language),
        npc_generator=npc_gen_mod.NPCGenerator(llm_client=clients.agent, language=language),
        data_miner=data_miner,
        item_generator=item_gen_mod.ItemGenerator(llm_client=clients.agent, language=language),
        world_reactor=world_reactor_mod.WorldReactor(llm_client=clients.agent, language=language),
        world_chronicler=world_chronicler_mod.WorldChronicler(llm_client=clients.agent, language=language),
        # Decision model: it runs inside Decide's parallel round trip alongside the router.
        anachronism_classifier=anachronism_mod.AnachronismClassifier(llm_client=clients.director, language=language),
        language=language,
    )


def restore_actors(
    director: director_mod.Director,
    game_state: gs_mod.GameState,
    llm_client: typing.Any,
    language: str,
) -> None:
    """Recreate Actor agents for every NPC in a restored game state.

    Each NPC is also (re-)registered as a graph node so memory edges have a valid endpoint.
    """
    from cast.performers.actor import Actor
    from knowledge.query import KnowledgeQueryEngine

    knowledge_graph = game_state.knowledge_graph
    for npc_uuid, npc in game_state.npcs.items():
        knowledge_graph.register_actor_node(
            npc_uuid,
            label=f"{npc.name} ({npc.occupation})",
        )
        actor = Actor(
            llm_client=llm_client,
            npc=npc,
            knowledge_query=KnowledgeQueryEngine(knowledge_graph),
            language=language,
        )
        director.register_actor(npc_uuid, actor)
