"""Factory helpers that wire LLM clients and the Director agent."""

from __future__ import annotations

from typing import NamedTuple

from cast.director.director import Director
from cast.performers import actor
from cast.performers.anachronism import AnachronismClassifier
from cast.performers.data_miner import DataMiner
from cast.performers.item_generator import ItemGenerator
from cast.performers.narrator import Narrator
from cast.performers.npc_generator import NPCGenerator
from cast.performers.scene_builder import SceneBuilder
from cast.performers.world_chronicler import WorldChronicler
from cast.performers.world_reactor import WorldReactor
from defaults.models import ModelConfig
from knowledge.memory import MemoryManager
from knowledge.query import KnowledgeQueryEngine
from llm.base_client import BaseLLMClient
from llm.factory import create_llm_client
from models.game_state import GameState
from timeline.event_manager import EventManager


class LLMClients(NamedTuple):
    director: BaseLLMClient
    agent: BaseLLMClient
    narrator: BaseLLMClient


def create_llm_clients(
    director_model: ModelConfig,
    agent_model: ModelConfig,
    narrator_model: ModelConfig,
    api_keys: dict[str, str | None],
) -> LLMClients:
    """Create one client per role, each with its provider's key."""
    return LLMClients(
        director=create_llm_client(director_model, api_key=api_keys.get(director_model.provider)),
        agent=create_llm_client(agent_model, api_key=api_keys.get(agent_model.provider)),
        narrator=create_llm_client(narrator_model, api_key=api_keys.get(narrator_model.provider)),
    )


def wire_director(
    clients: LLMClients,
    game_state: GameState,
    event_manager: EventManager,
    language: str,
    data_miner: DataMiner,
) -> Director:
    """Create the Director with all its agent dependencies.

    ``data_miner`` comes from the caller so fresh and restored games share one search provider (ADR-0007).
    """
    return Director(
        llm_client=clients.director,
        game_state=game_state,
        event_manager=event_manager,
        memory_manager=MemoryManager(graph=game_state.knowledge_graph, llm_client=clients.agent),
        scene_builder=SceneBuilder(llm_client=clients.agent, language=language),
        narrator=Narrator(llm_client=clients.narrator, language=language),
        npc_generator=NPCGenerator(llm_client=clients.agent, language=language),
        data_miner=data_miner,
        item_generator=ItemGenerator(llm_client=clients.agent, language=language),
        world_reactor=WorldReactor(llm_client=clients.agent, language=language),
        world_chronicler=WorldChronicler(llm_client=clients.agent, language=language),
        # Decision model: it runs inside Decide's parallel round trip alongside the router.
        anachronism_classifier=AnachronismClassifier(llm_client=clients.director, language=language),
        language=language,
    )


def restore_actors(director: Director, game_state: GameState, llm_client: BaseLLMClient, language: str) -> None:
    """Recreate Actor agents for every NPC in a restored game state.

    Each NPC is also (re-)registered as a graph node so memory edges have a valid endpoint.
    """
    knowledge_graph = game_state.knowledge_graph
    for npc_uuid, npc in game_state.npcs.items():
        knowledge_graph.register_actor_node(npc_uuid, label=f"{npc.name} ({npc.occupation})")
        restored = actor.Actor(
            llm_client=llm_client,
            npc=npc,
            knowledge_query=KnowledgeQueryEngine(knowledge_graph),
            language=language,
        )
        director.register_actor(npc_uuid, restored)
