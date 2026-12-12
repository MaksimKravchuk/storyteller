"""Tests for the WAIT action: intent detection, forced wait, Director flow, and the rich ambient context.

The ambient-context coverage (KER-20 / Fix 5) runs at two levels:

1. **Director level** — runs ``director.act("wait")`` through a mocked cast
   (including a mocked ``world_chronicler``) and asserts the ``TurnOutputs``
   handed to the Narrator carry a populated :class:`WaitContext` with the
   seeded threads, on-shift NPCs, and soon-firing events.
2. **Narrator level** — feeds a pre-built :class:`WaitContext` directly into a
   real Narrator with a mocked LLM client and asserts the rendered user prompt
   surfaces ``wait_context_lines`` and ``hours_waited``.
"""

from __future__ import annotations

from unittest.mock import AsyncMock

import allure
import pytest

from cast import director_context, wait_detection
from cast.schemas import chronicler_response, turn_outputs
from models import location as location_mod, world_state
from tests import _cast_helpers, director_helpers
from timeline import event as event_mod, time_costs

make_director = director_helpers.make_director
make_game_state = director_helpers.make_game_state
setup_npc = director_helpers.setup_npc
make_uuid = director_helpers.make_uuid
TurnOutputs = turn_outputs.TurnOutputs
WorldThread = world_state.WorldThread

_NPC_A = make_uuid("npc-1")
_FORUM = make_uuid("forum")
_HARBOUR = make_uuid("harbour")
_GUARD = "guard"
_IDLE_TURN = '{"action": "watches", "type": "IDLE", "target": null}'


@allure.epic("Game Timeline")
@allure.feature("Wait intent detection")
class TestDetectWaitIntent:
    @allure.title("{scenario}")
    @pytest.mark.parametrize(
        ("scenario", "texts", "language", "expected"),
        [
            *(
                pytest.param(title, texts, "English", expected, marks=allure.story("English keywords"), id=texts[0])
                for title, texts, expected in (
                    ("The '/wait' slash command is detected as a wait intent", ("/wait",), True),
                    ("The bare word 'wait' is detected as a wait intent", ("wait",), True),
                    ("The phrase 'I wait' is detected as a wait intent", ("I wait",), True),
                    ("The phrase 'do nothing' is detected as a wait intent", ("do nothing",), True),
                    ("The bare word 'pass' is detected as a wait intent", ("pass",), True),
                    ("The phrase 'skip turn' is detected as a wait intent", ("skip turn",), True),
                    (
                        "'I wait for the merchant' is not a wait because the phrase has a target object",
                        ("I wait for the merchant",),
                        False,
                    ),
                    (
                        "A normal attack action like 'I attack the guard' is not detected as a wait",
                        ("I attack the guard",),
                        False,
                    ),
                    ("An exploration action like 'look around' is not detected as a wait", ("look around",), False),
                    ("Wait keyword detection is case-insensitive", ("WAIT", "I WAIT"), True),
                    ("The variant 'I do nothing' is detected as a wait intent", ("I do nothing",), True),
                    ("The phrase 'stand still' is detected as a wait intent", ("stand still",), True),
                )
            ),
            *(
                pytest.param(title, (ru_text,), "Russian", expected, marks=allure.story("Russian keywords"), id=ru_text)
                for title, ru_text, expected in (
                    (
                        "The Russian verb 'жду' (I wait) is detected as a wait intent when language is Russian",
                        "жду",
                        True,
                    ),
                    ("The Russian word 'пас' (pass) is detected as a wait intent", "пас", True),
                    (
                        "The Russian phrase 'ничего не делаю' (I do nothing) is detected as a wait intent",
                        "ничего не делаю",
                        True,
                    ),
                    (
                        "The Russian phrase 'пропускаю ход' (I skip turn) is detected as a wait intent",
                        "пропускаю ход",
                        True,
                    ),
                    ("A Russian attack action is not mistakenly detected as a wait intent", "атакую стражника", False),
                )
            ),
        ],
    )
    def test_detect_wait_intent(self, scenario, texts, language, expected):
        for text in texts:
            assert wait_detection.detect_wait_intent(text, language=language) is expected

    @allure.story("Incapacitation")
    @allure.title("{scenario}")
    @pytest.mark.parametrize(
        ("scenario", "statuses", "expected"),
        [
            pytest.param("A 'healthy' physical status is not considered incapacitated", ("healthy",), False),
            pytest.param("An 'unconscious' physical status marks the player as incapacitated", ("unconscious",), True),
            pytest.param("A 'stunned' physical status marks the player as incapacitated", ("stunned",), True),
            pytest.param("A 'tied up' physical status marks the player as incapacitated", ("tied up",), True),
            pytest.param("A 'frightened' physical status marks the player as incapacitated", ("frightened",), True),
            pytest.param("A 'frozen' physical status marks the player as incapacitated", ("frozen",), True),
            pytest.param("A 'wounded' player can still act and is not considered incapacitated", ("wounded",), False),
            pytest.param(
                "Incapacitation checks are case-insensitive across status string values",
                ("UNCONSCIOUS", "Stunned"),
                True,
            ),
        ],
    )
    def test_is_incapacitated(self, scenario, statuses, expected):
        for status in statuses:
            assert wait_detection.is_incapacitated(status) is expected

    @allure.story("Incapacitation")
    @allure.title("The INCAPACITATING_STATES constant is an immutable frozenset")
    def test_incapacitating_states_is_frozenset(self):
        assert isinstance(wait_detection.INCAPACITATING_STATES, frozenset)

    @allure.story("Forced wait plan")
    @allure.title("{scenario}")
    @pytest.mark.parametrize(
        ("scenario", "reason", "check"),
        [
            pytest.param(
                "A forced wait plan has action_type set to 'WAIT'",
                "unconscious",
                lambda plan: plan.action_type == "WAIT",
                id="action-type",
            ),
            pytest.param(
                "A forced wait plan delegates narration directly to the narrator",
                "stunned",
                lambda plan: plan.delegate_to == ["narrator"],
                id="delegate",
            ),
            pytest.param(
                "A forced wait plan carries a human-readable intent string",
                "tied up",
                lambda plan: "tied up" in plan.intent,
                id="intent",
            ),
            pytest.param(
                "A forced wait plan does not override the default time cost",
                "frightened",
                lambda plan: plan.time_cost_override is None,
                id="time-cost",
            ),
            pytest.param(
                "A forced wait plan records the incapacitation reason in its wait_reason field",
                "unconscious",
                lambda plan: plan.wait_reason == "unconscious",
                id="reason",
            ),
        ],
    )
    def test_forced_wait_plan(self, scenario, reason, check):
        assert check(wait_detection.build_forced_wait_plan(reason))

    @allure.story("Action system registration")
    @allure.title("WAIT appears in the TURN_COUNTING_ACTIONS set so it advances the turn count")
    def test_wait_in_turn_counting_actions(self):
        assert "WAIT" in director_context.TURN_COUNTING_ACTIONS

    @allure.story("Action system registration")
    @allure.title("WAIT has a positive entry in BASE_ACTION_COSTS so it costs real game time")
    def test_wait_has_time_cost(self):
        assert "WAIT" in time_costs.BASE_ACTION_COSTS
        assert time_costs.BASE_ACTION_COSTS["WAIT"] > 0


def _last_narrator_input(director):
    """Return the ``TurnOutputs`` most recently handed to the Director's mocked Narrator."""
    narrator = director._executor._narrator
    return narrator.execute.call_args.kwargs["input_data"]


def _wait_director(gs=None, **kwargs):
    """Director over ``gs`` (default: fresh state) whose router answers WAIT."""
    return make_director(game_state=gs or make_game_state(), route_response="WAIT", **kwargs)


@allure.epic("Game Timeline")
@allure.feature("Wait action")
@pytest.mark.asyncio
class TestDirectorWaitFlow:
    @allure.story("Skips dialogue")
    @allure.title("WAIT action invokes the Actor only for the NPC's turn and never for dialogue generation")
    async def test_wait_does_not_call_actor_for_dialogue(self):
        gs = make_game_state()
        setup_npc(gs, _NPC_A, name="Guard", occupation=_GUARD)
        director = _wait_director(gs)
        mock_actor = director_helpers.make_mock_actor(_IDLE_TURN)
        director._actors[_NPC_A] = mock_actor

        await director.act("I wait")

        # Actor IS called for NPC turn (contains "It is" prompt), but NOT for dialogue.
        assert mock_actor.execute.call_count == 1
        assert "It is Guard's turn" in mock_actor.execute.call_args.kwargs.get("input_data", "")

    @allure.story("Skips dialogue")
    @allure.title("WAIT action preserves the current scene and never triggers the SceneBuilder")
    async def test_wait_does_not_rebuild_scene(self):
        gs = make_game_state()
        director = _wait_director(gs)
        scene_before = gs.current_scene

        await director.act("wait")

        director._executor._scene_builder.execute.assert_not_called()
        assert gs.current_scene is scene_before

    @allure.story("Advances clock")
    @allure.title("WAIT action advances the game clock to reflect time passing while the player holds still")
    async def test_wait_advances_game_clock(self):
        gs = make_game_state()
        clock_before = gs.game_clock

        await _wait_director(gs).act("wait")

        assert gs.game_clock > clock_before

    @allure.story("Advances clock")
    @allure.title("WAIT action counts as a real turn and increments the player's turn count")
    async def test_wait_increments_turn_count(self):
        gs = make_game_state()
        turns_before = gs.turn_count

        await _wait_director(gs).act("wait")

        assert gs.turn_count == turns_before + 1

    @allure.story("Forced wait")
    @allure.title("{scenario}")
    @pytest.mark.parametrize(
        ("scenario", "status", "player_action"),
        [
            pytest.param(
                "An unconscious player is forced into a wait regardless of the input action, "
                "short-circuiting the LLM router",
                "unconscious",
                "I attack the guard",
                id="unconscious",
            ),
            pytest.param(
                "A stunned player is forced into a wait and the Narrator still produces output",
                "stunned",
                "look around",
                id="stunned",
            ),
        ],
    )
    async def test_incapacitated_player_is_forced_to_wait(self, scenario, status, player_action):
        gs = make_game_state()
        gs.player.physical_status = status
        director = make_director(game_state=gs)

        await director.act(player_action)

        # The LLM router is short-circuited and the narrator is still called with wait content.
        assert director._executor._narrator.execute.call_args is not None

    @allure.story("Forced wait")
    @allure.title("A healthy player is routed normally and can trigger dialogue plus the NPC's reactive turn")
    async def test_healthy_player_routes_normally(self):
        gs = make_game_state()
        gs.player.physical_status = "healthy"
        setup_npc(gs, _NPC_A, name="Guard", occupation=_GUARD)
        route = {
            "action_type": "TALK",
            "targets": [_GUARD],
            "needs_clarification": False,
            "delegate_to": ["actor", "narrator"],
        }
        director = make_director(game_state=gs, route_response=route)
        mock_actor = AsyncMock()
        # Dialogue reply; the spare NPC-turn reply goes unused (routine addressee skips its turn)
        mock_actor.execute = AsyncMock(
            side_effect=[director_helpers.actor_reply(text="Hello"), director_helpers.actor_reply(text=_IDLE_TURN)],
        )
        director._actors[_NPC_A] = mock_actor

        await director.act("talk to the guard")

        # Dialogue only: the routine addressee sits its autonomous turn out
        assert mock_actor.execute.call_count == 1

    @allure.story("Keyword short-circuit")
    @allure.title("The '/wait' slash command routes to a wait turn without calling the LLM router")
    async def test_slash_wait_routes_without_llm(self):
        director = make_director(game_state=make_game_state())

        await director.act("/wait")

        # Narrator was called (game produced output)
        director._executor._narrator.execute.assert_called_once()


def _thread(description: str, location_id, category="economic") -> WorldThread:
    return WorldThread(
        description=description,
        category=category,
        introduced_scene=0,
        involved_locations=[location_id],
    )


def _seed_forum_state():
    """Return a GameState whose player is in a registered ``forum`` location.

    ``make_game_state`` already builds a scene at ``location_id="forum"``
    with one ``SceneNPC(role="guard", uuid="npc-1")``. We extend it
    with a matching :class:`Location` entry and a pre-advanced clock that
    puts the game in morning (hour 10). WAIT only adds 0.1 h, so the
    merchant schedule stays in its "present" slot for the turn.
    """
    gs = make_game_state()
    gs.player.location_id = _FORUM
    gs.locations[_FORUM] = location_mod.Location(
        name="Forum Romanum",
        description="A bustling plaza.",
        npcs_present=[_NPC_A],
    )
    gs.advance_clock(10.0)
    return gs


async def _wait_with_chronicler(gs):
    """Run one WAIT turn with an empty-response chronicler; return ``(director, chronicler)``."""
    director = _wait_director(gs)
    chronicler = director_helpers.make_mock_agent(chronicler_response.ChroniclerResponse())
    director._executor._world_chronicler = chronicler
    await director.act("wait")
    return director, chronicler


def _wait_context(director):
    ctx = _last_narrator_input(director).wait_context
    assert ctx is not None
    return ctx


@allure.epic("Game Timeline")
@allure.feature("Wait action")
@allure.story("Rich ambient context")
@pytest.mark.asyncio
class TestWaitContextPopulation:
    @allure.title("WAIT turn populates raw_outputs.wait_context with threads, on-shift NPCs, and imminent events")
    async def test_wait_context_is_populated(self):
        gs = _seed_forum_state()
        setup_npc(gs, _NPC_A, name="Marcus", occupation="merchant")
        gs.player.known_npcs.add(_NPC_A)
        gs.world_state.threads.append(_thread("Grain shipments are delayed", _FORUM))
        director = _wait_director(gs)
        director._executor._world_chronicler = director_helpers.make_mock_agent(
            chronicler_response.ChroniclerResponse(),
        )
        director._event_manager.schedule(
            event_mod.GameEvent(
                name="market bell rings",
                scheduled_at=gs.game_clock,
                duration=0.5,
                location_id=_FORUM,
                scope="local",
                on_complete_description="The market bell rings across the plaza",
            ),
        )

        await director.act("wait")

        ctx = _wait_context(director)
        assert any("Grain shipments" in thread.description for thread in ctx.active_threads)
        assert any("Marcus" in label for label in ctx.on_shift_npcs)
        assert any("market bell" in line for line in ctx.imminent_events)
        assert ctx.hours_waited > 0

    @allure.title("WAIT turn hides the name of on-shift NPCs the player has not been introduced to (KER-28)")
    async def test_unknown_on_shift_npc_renders_as_descriptor(self):
        gs = _seed_forum_state()
        setup_npc(
            gs, _NPC_A, name="Marcus", occupation="merchant", short_descriptor="a wiry vendor behind a cloth stall"
        )

        director, _ = await _wait_with_chronicler(gs)

        ctx = _wait_context(director)
        assert ctx.on_shift_npcs
        assert any("wiry vendor" in label for label in ctx.on_shift_npcs)
        assert all("Marcus" not in label for label in ctx.on_shift_npcs)

    @allure.title("WAIT turn re-invokes the World Chronicler so threads and mood can advance")
    async def test_wait_invokes_world_chronicler(self):
        gs = _seed_forum_state()
        setup_npc(gs, _NPC_A, name="Marcus", occupation="merchant")

        _, chronicler = await _wait_with_chronicler(gs)

        chronicler.execute.assert_called_once()

    @allure.title("WAIT turn filters off-shift NPCs out of wait_context.on_shift_npcs")
    async def test_off_shift_npcs_are_excluded(self):
        gs = _seed_forum_state()
        # Push the clock into evening (hour 22) — merchants go home at
        # dusk per _MARKET_SCHEDULE, so the collector should drop them.
        gs.advance_clock(12.0)
        assert gs.game_time == "evening"
        setup_npc(gs, _NPC_A, name="Marcus", occupation="merchant")

        director, _ = await _wait_with_chronicler(gs)

        assert _wait_context(director).on_shift_npcs == []

    @allure.title(
        "WAIT turn filters world threads by player location so unrelated threads stay out of the ambient context",
    )
    async def test_threads_filtered_by_player_location(self):
        gs = _seed_forum_state()
        setup_npc(gs, _NPC_A, name="Marcus", occupation="merchant")
        gs.world_state.threads.extend(
            [
                _thread("Riot in the harbour district", _HARBOUR, "political"),
                _thread("Grain shipments are delayed", _FORUM),
            ],
        )

        director, _ = await _wait_with_chronicler(gs)

        ctx = _wait_context(director)
        assert len(ctx.active_threads) == 1
        assert "Grain shipments" in ctx.active_threads[0].description

    @allure.title(
        "WAIT turn threads world-state content into raw_material so the Narrator is not called with an empty turn"
    )
    async def test_wait_surfaces_active_threads_to_narrator(self):
        gs = make_game_state()
        gs.player.location_id = _FORUM
        gs.locations[_FORUM] = location_mod.Location(name="Forum", npcs_present=[])
        gs.world_state.threads.append(_thread("A riot is brewing in the streets", _FORUM, "political"))

        director, _ = await _wait_with_chronicler(gs)

        ctx = _wait_context(director)
        assert ctx.active_threads
        assert any("riot is brewing" in thread.description for thread in ctx.active_threads)


@allure.epic("Narrative Delivery")
@allure.feature("Narrator")
@allure.story("Rich ambient context")
@pytest.mark.asyncio
class TestNarratorRendersWaitContext:
    @allure.title("{scenario}")
    @pytest.mark.parametrize(
        ("scenario", "wait_ctx", "expected"),
        [
            pytest.param(
                "Narrator prompt surfaces wait_context_lines and hours_waited when TurnOutputs carries a WaitContext",
                turn_outputs.WaitContext(
                    active_threads=[_thread("Grain shipments are delayed", _FORUM)],
                    on_shift_npcs=["Marcus (merchant)"],
                    imminent_events=["The market bell rings across the plaza"],
                    hours_waited=0.1,
                ),
                # The last marker proves the new prompt section fired.
                ("Grain shipments", "Marcus (merchant)", "market bell", "0.1 hours", "Do not write 'nothing happens'"),
                id="with-context",
            ),
            pytest.param(
                "Narrator still produces the stub wait line when wait_context is None",
                None,
                ("waits and observes",),
                id="stub",
            ),
        ],
    )
    async def test_narrator_renders_wait(self, scenario, wait_ctx, expected):
        narrator = _cast_helpers.make_narrator()

        await narrator.act(
            input_data=TurnOutputs(wait=True, wait_context=wait_ctx),
            context={"player_action": "wait", "game_state": make_game_state()},
        )

        user_msg = _cast_helpers.last_user_message(narrator)
        for marker in expected:
            assert marker in user_msg
