"""Common wiring for evals that start with a prepared scene."""

from collections.abc import Sequence

from cast.performers.narrator import Narrator
from config import get_api_key_for_provider, load_config, resolve_model_config
from knowledge.graph import KnowledgeGraph
from llm.factory import create_llm_client
from models.game_state import GameState, PlayerState
from models.location import Location
from models.npc_card import NPCCard
from models.scene import Scene, SceneNPC
from models.setting import Setting


def build_narrator(language: str) -> Narrator:
    """Run the configured Narrator against prepared turn outputs, without other performers."""
    cfg = load_config()
    model = resolve_model_config(cfg.narrator_model)
    api_key = get_api_key_for_provider(model.provider, cfg)
    if not api_key:
        raise RuntimeError(f"Missing API key for narrator provider: {model.provider}")
    return Narrator(llm_client=create_llm_client(model, api_key=api_key), language=language)


def rome(summary: str) -> Setting:
    return Setting(name="Ancient Rome", time_period="1st century AD", region="Italy", summary=summary)


def in_scene(
    setting: Setting,
    location: Location,
    scene: Scene,
    player: PlayerState,
    npcs: Sequence[NPCCard] = (),
) -> GameState:
    """Seat the supplied cast at the starting place and register them for memory retrieval."""
    graph = KnowledgeGraph()
    player.location_id = location.uuid
    scene.points_of_interest = [poi.model_copy(deep=True) for poi in location.points_of_interest]
    for npc in npcs:
        npc.location_id = location.uuid
        location.add_npc(npc.uuid)
        scene.npcs_present.append(SceneNPC(role=npc.occupation, uuid=npc.uuid))
        graph.register_actor_node(npc.uuid, label=f"{npc.name} ({npc.occupation})")
    return GameState(
        setting=setting,
        knowledge_graph=graph,
        player=player,
        locations={location.uuid: location},
        npcs={card.uuid: card for card in npcs},
        current_scene=scene,
        game_time=scene.time_of_day,
    )
