"""Tests for Director core: private attributes and game state scene fields."""

from __future__ import annotations

from unittest.mock import MagicMock

import allure
import pytest

from cast import director_context as director_context_mod, director_execution, player_context as player_context_mod
from cast.schemas import turn_outputs
from knowledge.graph import KnowledgeGraph
from llm import call_logger as call_logger_mod, turn_event_logger as turn_event_logger_mod
from models import game_state as game_state_mod, npc_card as npc_card_mod, scene as scene_mod, setting as setting_mod
from prompts import director_prompts as director_prompts_mod, director_prompts_ru as director_prompts_ru_mod
from tests import _uuid_helpers as _uuid_helpers_mod, director_helpers as director_helpers_mod

ContextFormatter = director_context_mod.ContextFormatter
PlayerUtterance = player_context_mod.PlayerUtterance
current_session_id = call_logger_mod.current_session_id
get_and_clear_events = turn_event_logger_mod.get_and_clear_events
reset_events = turn_event_logger_mod.reset_events
GameState = game_state_mod.GameState
NPCCard = npc_card_mod.NPCCard
Scene = scene_mod.Scene
SceneNPC = scene_mod.SceneNPC
Setting = setting_mod.Setting
DIRECTOR_SYSTEM = director_prompts_mod.DIRECTOR_SYSTEM
DIRECTOR_SYSTEM_RU = director_prompts_ru_mod.DIRECTOR_SYSTEM_RU
make_uuid = _uuid_helpers_mod.make_uuid
make_director = director_helpers_mod.make_director
make_game_state = director_helpers_mod.make_game_state
make_mock_actor = director_helpers_mod.make_mock_actor

_CAST_AGENT_ATTRS = ("scene_builder", "narrator", "npc_generator", "data_miner", "item_generator")


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("Director orchestration")
class TestDirectorPrivateAttrs:
    """Director stores deps/cast as private attrs, not public."""

    @allure.story("Private attribute encapsulation")
    @allure.title("Director does not expose game_state as a public attribute")
    def test_no_public_game_state(self):
        director = make_director()
        assert not hasattr(director, "game_state")
        assert director._game_state is not None

    @allure.story("Private attribute encapsulation")
    @allure.title("Cast agent names do not leak onto the Director as public attributes")
    def test_no_public_cast_attrs(self):
        director = make_director()
        for attr in _CAST_AGENT_ATTRS:
            assert not hasattr(director, attr), "Director should not have public attr {0}".format(attr)

    @allure.story("Private attribute encapsulation")
    @allure.title("Director keeps its actors registry as a private dict (_actors) rather than a public attribute")
    def test_actors_private(self):
        director = make_director()
        assert not hasattr(director, "actors")
        assert isinstance(director._actors, dict)


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("Director orchestration")
class TestGameStateSceneFields:
    @allure.story("GameState scene fields")
    @allure.title("A freshly created GameState starts with scene_number set to zero")
    def test_initial_scene_number(self):
        gs = make_game_state()
        assert gs.scene_number == 0

    @allure.story("GameState scene fields")
    @allure.title("A freshly created GameState has an empty scene_conversation_log")
    def test_initial_scene_conversation_log(self):
        gs = make_game_state()
        assert not gs.scene_conversation_log


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("Director orchestration")
@allure.story("Clock-advance telemetry")
@allure.title("_advance_clock_and_tick_background records exactly one clock_advance turn event")
@pytest.mark.asyncio
async def test_clock_advance_emits_turn_event():
    director = make_director()
    current_session_id.set("sess-clock")
    reset_events()
    clock_before = director._game_state.game_clock

    await director._advance_clock_and_tick_background("EXPLORE", None)

    clock_events = [e for e in get_and_clear_events() if e["event_type"] == "clock_advance"]
    assert len(clock_events) == 1
    event = clock_events[0]
    payload = event["payload"]
    assert event["agent_name"] == "Director"
    assert payload["action_type"] == "EXPLORE"
    assert payload["hours"] >= 0
    assert payload["clock_before"] == clock_before
    assert payload["clock_after"] == clock_before + payload["hours"]
    assert payload["completed_events"] == []


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("Director orchestration")
@allure.story("Clock-advance telemetry")
@allure.title("clock_advance payload lists the names of events completed by the advance")
@pytest.mark.asyncio
async def test_clock_advance_lists_completed_events():
    director = make_director()
    from timeline.event import GameEvent

    gs = director._game_state
    director._event_manager.schedule(
        GameEvent(name="Guard patrol concludes", scheduled_at=gs.game_clock, duration=0.5),
    )
    current_session_id.set("sess-clock-completed")
    reset_events()

    # WAIT advances the clock far enough to complete the 0.5h event.
    await director._advance_clock_and_tick_background("WAIT", 1.0)

    clock_events = [e for e in get_and_clear_events() if e["event_type"] == "clock_advance"]
    assert len(clock_events) == 1
    assert clock_events[0]["payload"]["completed_events"] == ["Guard patrol concludes"]


_HOSTILE = "hostile"


_NPC_A = make_uuid("npc-1")


_GUARD_NAME = "Guard"


_CITY_GUARD = "city guard"


_COMBAT_SKILL = "combat_skill"


_INPUT_DATA = "input_data"


@allure.epic("Combat & Action Resolution")
@allure.feature("Combat routing")
class TestCombatDiceIntegration:
    @allure.story("Dice injection into actor input")
    @allure.title("An aggressive player action against a guard injects [DICE ROLL:] and OUTCOME: into actor input")
    @pytest.mark.asyncio
    async def test_aggressive_action_injects_dice_roll(self):
        director, mock_actor = self._build(is_aggressive=True)
        await director.act("punch the guard")
        # First call is dialogue, second is NPC turn
        call_args = mock_actor.execute.call_args_list[0]
        input_text = call_args.kwargs.get(_INPUT_DATA) or call_args.args[0]
        assert "[DICE ROLL:" in input_text
        assert "OUTCOME:" in input_text

    @allure.story("Dice injection into actor input")
    @allure.title("A non-aggressive talk action does not inject any combat dice marker into the actor input")
    @pytest.mark.asyncio
    async def test_non_aggressive_action_no_dice_roll(self):
        director, mock_actor = self._build(is_aggressive=False)
        await director.act("talk to the guard")
        call_args = mock_actor.execute.call_args
        input_text = call_args.kwargs.get(_INPUT_DATA) or call_args.args[0]
        assert "[DICE ROLL:" not in input_text

    @allure.story("Contest roll propagation to narrator")
    @allure.title("The narrator receives the contest_roll attached to each dialogue entry for aggressive actions")
    @pytest.mark.asyncio
    async def test_combat_roll_included_in_dialogue_result(self):
        director, _ = self._build(is_aggressive=True)
        await director.act("attack guard")
        narrator_call = director._executor._narrator.execute.call_args
        raw_input = narrator_call.kwargs.get(_INPUT_DATA) or narrator_call.args[0]
        dialogue = raw_input.dialogue
        assert len(dialogue) == 1
        assert dialogue[0].contest_roll is not None

    @allure.story("Skill bonus defaults")
    @allure.title("An NPC without a combat_skill attribute still receives a default +3 bonus in the combat roll")
    @pytest.mark.asyncio
    async def test_npc_without_combat_skill_uses_default(self):
        director, _ = self._build(is_aggressive=True, combat_skill=0)
        npc = NPCCard(name="Merchant", occupation="merchant")
        npc.uuid = _NPC_A
        director._game_state.npcs[_NPC_A] = npc
        mock_actor = make_mock_actor("*cowers*")
        director._actors[_NPC_A] = mock_actor
        await director.act("punch the merchant")
        # First call is dialogue
        call_args = mock_actor.execute.call_args_list[0]
        input_text = call_args.kwargs.get(_INPUT_DATA) or call_args.args[0]
        assert "+3]" in input_text

    def _build(self, is_aggressive, combat_skill=5):
        gs = make_game_state()
        npc = NPCCard(
            name=_GUARD_NAME,
            occupation=_CITY_GUARD,
            attributes={_COMBAT_SKILL: combat_skill},
        )
        npc.uuid = _NPC_A
        gs.npcs[_NPC_A] = npc
        director = make_director(
            game_state=gs,
            route_response={
                "action_type": "INTERACT",
                "is_aggressive": is_aggressive,
                "targets": ("guard",),
                "needs_clarification": False,
                "delegate_to": ["actor", "narrator"],
            },
        )
        mock_actor = make_mock_actor("*fights back*")
        director._actors[_NPC_A] = mock_actor
        return director, mock_actor


@allure.epic("NPC Interaction")
@allure.feature("Director prompt context")
@allure.story("Setting worldview context")
@allure.title("Director English prompt renders technologies and social structure beside time period")
def test_director_english_prompt_renders_setting_worldview_vars() -> None:
    rendered = DIRECTOR_SYSTEM.render(
        setting_name="Rome",
        time_period="1 AD",
        setting_technologies="aqueducts, wax tablets",
        social_structure="senators, equites, plebs, freedmen, and enslaved people",
        player_appearance="grey hoodie",
        player_inventory="phone",
        scene_description="Forum",
        npcs_present="None",
        points_of_interest="None",
        game_time="morning",
        game_clock="6.0",
        language="English",
    )

    assert "Time period: 1 AD" in rendered
    assert "Technologies: aqueducts, wax tablets" in rendered
    assert "Social structure: senators, equites, plebs, freedmen, and enslaved people" in rendered


@allure.epic("NPC Interaction")
@allure.feature("Director prompt context")
@allure.story("Setting worldview context")
@allure.title("Director Russian prompt renders technologies and social structure beside time period")
def test_director_russian_prompt_renders_setting_worldview_vars() -> None:
    rendered = DIRECTOR_SYSTEM_RU.render(
        setting_name="Рим",
        time_period="1 век н.э.",
        setting_technologies="акведуки, восковые таблички",
        social_structure="сенаторы, всадники, плебеи, вольноотпущенники и рабы",
        player_appearance="серый плащ",
        player_inventory="телефон",
        scene_description="Форум",
        npcs_present="Нет",
        points_of_interest="Нет",
        game_time="утро",
        game_clock="6.0",
        language="Russian",
    )

    assert "Период: 1 век н.э." in rendered
    assert "Технологии: акведуки, восковые таблички" in rendered
    assert "Социальная структура: сенаторы, всадники, плебеи, вольноотпущенники и рабы" in rendered


_DEFAULT_APPEARANCE = "unremarkable"


_REAL_APPEARANCE = "190 cm Slav in dark furs"


@allure.epic("NPC short-term memory")
@allure.feature("Player utterance rendering")
@allure.story("Verb mapping")
@allure.title("TALK renders as a quoted speech sentence with appearance descriptor")
def test_talk_renders_as_speech_with_appearance() -> None:
    rendered = PlayerUtterance(
        appearance=_REAL_APPEARANCE,
        action_type="TALK",
        text="Hello, bro.",
    ).render()
    assert rendered == 'The 190 cm Slav in dark furs says: "Hello, bro."'


@allure.epic("NPC short-term memory")
@allure.feature("Player utterance rendering")
@allure.story("Verb mapping")
@allure.title("ATTACK renders as a non-quoted action sentence")
def test_attack_renders_as_action() -> None:
    rendered = PlayerUtterance(
        appearance=_REAL_APPEARANCE,
        action_type="ATTACK",
        text="lunges with a dagger",
    ).render()
    assert rendered == "The 190 cm Slav in dark furs attacks: lunges with a dagger"


@allure.epic("NPC short-term memory")
@allure.feature("Player utterance rendering")
@allure.story("Verb mapping")
@allure.title("INTIMIDATE / PERSUADE / DECEIVE quote the text as direct speech")
def test_speech_verbs_quote_text() -> None:
    intimidate = PlayerUtterance(_REAL_APPEARANCE, "INTIMIDATE", "do as I say").render()
    persuade = PlayerUtterance(_REAL_APPEARANCE, "PERSUADE", "trust me").render()
    deceive = PlayerUtterance(_REAL_APPEARANCE, "DECEIVE", "I am the king").render()
    assert intimidate == 'The 190 cm Slav in dark furs snarls: "do as I say"'
    assert persuade == 'The 190 cm Slav in dark furs urges: "trust me"'
    assert deceive == 'The 190 cm Slav in dark furs claims: "I am the king"'


@allure.epic("NPC short-term memory")
@allure.feature("Player utterance rendering")
@allure.story("Verb mapping")
@allure.title("Movement / exploration verbs render as actions, not speech")
def test_movement_verbs_render_as_actions() -> None:
    move = PlayerUtterance(_REAL_APPEARANCE, "MOVE", "heads to the gate").render()
    explore = PlayerUtterance(_REAL_APPEARANCE, "EXPLORE", "scans the stalls").render()
    look = PlayerUtterance(_REAL_APPEARANCE, "LOOK", "studies the statue").render()
    stealth = PlayerUtterance(_REAL_APPEARANCE, "STEALTH", "skirts the columns").render()
    assert move == "The 190 cm Slav in dark furs moves, doing: heads to the gate"
    assert explore == "The 190 cm Slav in dark furs looks around, doing: scans the stalls"
    assert look == "The 190 cm Slav in dark furs looks around, doing: studies the statue"
    assert stealth == "The 190 cm Slav in dark furs slips through, doing: skirts the columns"


@allure.epic("NPC short-term memory")
@allure.feature("Player utterance rendering")
@allure.story("Verb mapping")
@allure.title("Unknown action_type falls back to the generic 'does' verb")
def test_unknown_action_type_uses_default_verb() -> None:
    rendered = PlayerUtterance(_REAL_APPEARANCE, "BANANA", "trips").render()
    assert rendered == "The 190 cm Slav in dark furs does: trips"


@allure.epic("NPC short-term memory")
@allure.feature("Player utterance rendering")
@allure.story("Verb mapping")
@allure.title("action_type is matched case-insensitively")
def test_action_type_matched_case_insensitively() -> None:
    rendered = PlayerUtterance(_REAL_APPEARANCE, "talk", "Hi").render()
    assert rendered == 'The 190 cm Slav in dark furs says: "Hi"'


@allure.epic("NPC short-term memory")
@allure.feature("Player utterance rendering")
@allure.story("Descriptor drop")
@allure.title("Placeholder appearance drops the 'The <descriptor>' prefix and uses 'Player' instead")
def test_unremarkable_appearance_drops_descriptor() -> None:
    rendered = PlayerUtterance(
        appearance=_DEFAULT_APPEARANCE,
        action_type="TALK",
        text="Hello.",
    ).render()
    assert rendered == 'Player says: "Hello."'


@allure.epic("NPC short-term memory")
@allure.feature("Player utterance rendering")
@allure.story("Descriptor drop")
@allure.title("Empty appearance also falls back to the bare 'Player <verb>: ...' form")
def test_empty_appearance_drops_descriptor() -> None:
    rendered = PlayerUtterance(appearance="", action_type="MOVE", text="walks east").render()
    assert rendered == "Player moves, doing: walks east"


class _CapturingPerformer:
    """Minimal stub that records ``set_context`` kwargs for rendering."""

    def __init__(self) -> None:
        self.kwargs: dict[str, str] = {}

    def set_context(self, **kwargs: str) -> None:
        self.kwargs.update(kwargs)


@allure.epic("NPC Interaction")
@allure.feature("Director context formatting")
@allure.story("NPC label formatting")
@allure.title("The Director's rendered system prompt names each present NPC's occupation")
def test_director_system_prompt_carries_npc_occupation() -> None:
    npc = NPCCard(name="Marcus", occupation="forum guard", physical_status="healthy")
    setting = Setting(name="Rome", time_period="1 AD", region="Italy", summary="")
    gs = GameState(setting=setting, knowledge_graph=KnowledgeGraph())
    gs.npcs[npc.uuid] = npc
    gs.current_scene = Scene(
        location_id=make_uuid("forum"),
        description="A quiet Roman forum.",
        npcs_present=[SceneNPC(role="forum guard", uuid=npc.uuid)],
    )
    performer = _CapturingPerformer()

    ContextFormatter(gs).sync_context(performer)
    rendered = DIRECTOR_SYSTEM.render(language="English", **performer.kwargs)

    assert "NPCs present:\n- Marcus, forum guard" in rendered


def _build_plan_executor() -> tuple[director_execution.PlanExecutor, GameState]:
    setting = Setting(name="Rome", time_period="1 AD", region="Italy", summary="")
    gs = GameState(setting=setting, knowledge_graph=KnowledgeGraph())
    mock = MagicMock()
    executor = director_execution.PlanExecutor(
        game_state=gs,
        events=mock,
        event_manager=mock,
        dialogue=mock,
        retaliation=mock,
        npc_turns=mock,
        npc_ticker=mock,
        memory_manager=mock,
        scene_builder=mock,
        narrator=mock,
        npc_generator=mock,
        data_miner=mock,
        item_generator=mock,
        register_npc_fn=lambda _card: None,
    )
    return executor, gs


@allure.epic("Memory & Persistence")
@allure.feature("GameState model")
@allure.story("Player event log")
@allure.title("Appends new_npcs, completed_events, and object_interactions lines verbatim")
def test_event_log_collects_narrator_strings() -> None:
    executor, gs = _build_plan_executor()
    raw = turn_outputs.TurnOutputs(
        new_npcs=["Marcus (legionary)"],
        completed_events=["The temple bell tolls noon."],
        object_interactions=["The clay amphora shatters."],
    )

    executor._append_player_event_log(raw)

    assert gs.player.player_event_log == [
        "Marcus (legionary)",
        "The temple bell tolls noon.",
        "The clay amphora shatters.",
    ]


@allure.epic("Memory & Persistence")
@allure.feature("GameState model")
@allure.story("Player event log")
@allure.title("Leaves the log untouched on a turn that produced none of the tracked outputs")
def test_event_log_noop_when_nothing_to_log() -> None:
    executor, gs = _build_plan_executor()
    gs.player.player_event_log = ["earlier entry"]

    executor._append_player_event_log(turn_outputs.TurnOutputs())

    assert gs.player.player_event_log == ["earlier entry"]


@allure.epic("Memory & Persistence")
@allure.feature("GameState model")
@allure.story("Player event log")
@allure.title("Caps the log at 30 entries, trimming the oldest off the front")
def test_event_log_trims_to_cap() -> None:
    executor, gs = _build_plan_executor()
    gs.player.player_event_log = [f"old-{idx}" for idx in range(28)]
    raw = turn_outputs.TurnOutputs(
        new_npcs=["new-a", "new-b", "new-c", "new-d"],
    )

    executor._append_player_event_log(raw)

    assert len(gs.player.player_event_log) == 30
    assert gs.player.player_event_log[0] == "old-2"
    assert gs.player.player_event_log[-1] == "new-d"
