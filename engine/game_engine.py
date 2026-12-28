"""Game Engine — top-level public API for the text quest."""

from __future__ import annotations

from functools import partial

from cast.director.director import Director
from cast.performers.data_miner import DataMiner
from cast.performers.item_generator import ItemGenerator
from cast.schemas.responses import StartingEquipment
from defaults.models import AI_MODELS, ModelConfig
from engine import setting_seed
from engine.engine_wiring import LLMClients, create_llm_clients, restore_actors, wire_director
from engine.moderation import Moderator, moderate_input, moderate_narration
from knowledge.graph import KnowledgeGraph
from models.game_state import GameState, PlayerState
from models.inventory import Item, inventory_entries
from models.player_character_input import PlayerCharacterInput
from research.search import BaseSearchClient
from timeline.event import GameEvent
from timeline.event_manager import EventManager

_OPENING_SCENE_PROMPT = (
    "Look around and describe the starting scene. For any premise involving social investigation, rumor-gathering, "
    "bargaining, testimony, or asking locals for information, include at least one named, addressable NPC or an "
    "explicit immediate path to one, with a visible social affordance the player can act on."
)


def _apply_character_to_player(player: PlayerState, character: PlayerCharacterInput) -> None:
    """Apply onboarding character to player; blank name keeps anonymous default."""
    if character.name:
        player.name = character.name
    player.appearance = character.appearance
    player.inventory = inventory_entries(character.inventory, player.uuid)
    player.origin_era = character.origin_era


def _hide_opening_prompt_from_player_history(game_state: GameState) -> None:
    """Keep the internal opening-scene prompt out of player-visible turn history."""
    if not game_state.conversation_log:
        return
    opening_entry = game_state.conversation_log[-1]
    if opening_entry.get("player_action") != _OPENING_SCENE_PROMPT:
        return
    opening_entry.pop("player_action", None)
    opening_entry["turn"] = 0
    game_state.turn_count = 0
    game_state.round_number = 0
    scene_log = game_state.scene_conversation_log
    if scene_log and scene_log[-1].get("player_action") == _OPENING_SCENE_PROMPT:
        scene_log.pop()


class GameEngine:
    """Top-level API: ``start_game`` or ``restore_session`` once, then ``process_action`` per turn."""

    def __init__(
        self,
        *,
        director_model: ModelConfig = AI_MODELS.gpt6_luna,
        agent_model: ModelConfig = AI_MODELS.gpt6_luna,
        narrator_model: ModelConfig = AI_MODELS.gpt6_luna,
        api_keys: dict[str, str | None] | None = None,
        language: str = "English",
        moderator: Moderator | None = None,
        search_client: BaseSearchClient | None = None,
    ):
        self._director_model = director_model
        self._agent_model = agent_model
        self._narrator_model = narrator_model
        self._api_keys = api_keys or {}
        self._language = language
        self._moderator = moderator
        self._search_client = search_client

        self._director: Director | None = None
        self._game_state: GameState | None = None
        self._knowledge_graph: KnowledgeGraph | None = None
        self._event_manager: EventManager | None = None

    async def start_game(
        self,
        setting_description: str,
        character: PlayerCharacterInput | None = None,
    ) -> str:
        """Research the setting, seed the world, wire the cast, and return the opening narration.

        ``character`` is optional; omitting it keeps the anonymous player defaults.
        """
        clients = self._make_clients()
        data_miner = DataMiner(llm_client=clients.agent, language=self._language, search_client=self._search_client)
        setting = await data_miner.execute(setting_description)

        self._knowledge_graph = KnowledgeGraph()
        setting_seed.populate_graph_from_setting(self._knowledge_graph, setting)
        self._game_state = GameState(setting=setting, knowledge_graph=self._knowledge_graph)
        setting_seed.materialise_setting_locations(self._game_state)
        if setting.opening_inventory and not (character and character.inventory):
            carried = list(dict.fromkeys(item.strip() for item in setting.opening_inventory if item.strip()))
            character = (character or PlayerCharacterInput()).model_copy(update={"inventory": carried})
        if character is not None:
            names = [item for item in character.inventory if isinstance(item, str)]
            if names or character.appearance:
                generator = ItemGenerator(llm_client=clients.agent, language=self._language)
                gear: StartingEquipment = await generator.execute(
                    character, context={"mode": "starting", "game_state": self._game_state, "names": names}
                )
                inventory: list[Item | str] = list(character.inventory)
                if len(gear.expanded) == len(names):
                    generated = iter(gear.expanded)
                    inventory = [next(generated) if isinstance(item, str) else item for item in inventory]
                character = character.model_copy(
                    update={"inventory": [*inventory, *gear.outfit], "appearance": gear.appearance}
                )
            _apply_character_to_player(self._game_state.player, character)
        if setting.opening_hour is not None and setting.opening_hour in range(24):
            self._game_state.advance_clock(setting.opening_hour)
        self._event_manager = EventManager(game_state=self._game_state, knowledge_graph=self._knowledge_graph)

        self._director = wire_director(clients, self._game_state, self._event_manager, self._language)
        opening_narration = await self._director.execute(_OPENING_SCENE_PROMPT, context={"opening": True})
        _hide_opening_prompt_from_player_history(self._game_state)
        return opening_narration

    async def process_action(self, player_action: str, *, selected_item_id: str | None = None) -> str:
        """Process a player action and return the narrated response.

        With a :class:`Moderator` wired, a flagged action raises
        :class:`safety.moderator.SafetyRejectedError` and flagged prose is replaced by a safe fallback.
        Inside a bound :mod:`llm.turn_stream` the prose also streams live, moderated per sentence.
        """
        director = self._director
        if not director:
            raise RuntimeError("Game not started. Call start_game() first.")
        # Inbound moderation runs inside the Director's Decide phase, in parallel with routing.
        context = {"moderate_input": partial(moderate_input, self._moderator), "selected_item_id": selected_item_id}
        return await moderate_narration(self._moderator, lambda: director.execute(player_action, context=context))

    def assert_running(self) -> tuple[GameState, KnowledgeGraph, EventManager]:
        """Return (game_state, knowledge_graph, event_manager), raising if not started."""
        if self._game_state is None or self._knowledge_graph is None or self._event_manager is None:
            raise RuntimeError("Game not started. Call start_game() first.")
        return self._game_state, self._knowledge_graph, self._event_manager

    async def restore_session(
        self,
        game_state: GameState,
        knowledge_graph: KnowledgeGraph,
        events: list[GameEvent],
    ) -> None:
        """Rewire all agents around previously saved state (instead of ``start_game()``)."""
        self._game_state = game_state
        self._knowledge_graph = knowledge_graph
        self._event_manager = EventManager(game_state=self._game_state, knowledge_graph=self._knowledge_graph)
        self._event_manager.all_events = events

        clients = self._make_clients()
        self._director = wire_director(clients, self._game_state, self._event_manager, self._language)
        restore_actors(self._director, self._game_state, clients.agent, self._language)

    def _make_clients(self) -> LLMClients:
        return create_llm_clients(self._director_model, self._agent_model, self._narrator_model, self._api_keys)
