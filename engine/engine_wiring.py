"""Factory helpers that wire LLM clients and the Director agent."""

from __future__ import annotations

import typing

from cast import (
    anachronism as anachronism_mod,
    data_miner as data_miner_mod,
    director as director_mod,
    dramaturge as dramaturge_mod,
)
from cast import item_generator as item_gen_mod, world_chronicler as world_chronicler_mod
from cast import narrator as narrator_mod, npc_generator as npc_gen_mod, scene_builder as scene_builder_mod
from defaults.models import ModelConfig
from knowledge import memory as memory_mod
from llm.factory import create_llm_client
from models import game_state as gs_mod
from timeline import event_manager as event_manager_mod


class LLMClients(typing.NamedTuple):
    """LLM clients for the engine roles; ``dramaturge`` is ``None`` when that feature is off."""

    director: typing.Any
    agent: typing.Any
    narrator: typing.Any
    dramaturge: typing.Any | None = None


def create_llm_clients(
    director_model: ModelConfig,
    agent_model: ModelConfig,
    narrator_model: ModelConfig,
    api_keys: dict[str, str | None],
    dramaturge_model: ModelConfig | None = None,
) -> LLMClients:
    """Create LLM clients for director, agent, narrator, and dramaturge roles."""
    models = (director_model, agent_model, narrator_model, dramaturge_model)
    # Field order of LLMClients: director, agent, narrator, dramaturge.
    return LLMClients._make(_client_for(model, api_keys) for model in models)


def _client_for(model: ModelConfig | None, api_keys: dict[str, str | None]) -> typing.Any:
    """Build one role's client with its provider's key; ``None`` model (disabled role) → no client."""
    if model is None:
        return None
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
    dramaturge: typing.Any | None = None
    if clients.dramaturge is not None:
        dramaturge = dramaturge_mod.Dramaturge(llm_client=clients.dramaturge, language=language)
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
        world_chronicler=world_chronicler_mod.WorldChronicler(llm_client=clients.agent, language=language),
        dramaturge=dramaturge,
        anachronism_classifier=anachronism_mod.AnachronismClassifier(llm_client=clients.agent, language=language),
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
    from cast.actor import Actor
    from knowledge.query import KnowledgeQueryEngine

    knowledge_graph = game_state.knowledge_graph
    for npc_uuid, npc in game_state.npcs.items():
        knowledge_graph.register_actor_node(
            npc_uuid,
            label="{0} ({1})".format(npc.name, npc.occupation),
        )
        actor = Actor(
            llm_client=llm_client,
            npc=npc,
            knowledge_query=KnowledgeQueryEngine(knowledge_graph),
            language=language,
        )
        director.register_actor(npc_uuid, actor)
