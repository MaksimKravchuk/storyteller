"""Tests for the Narrator: prompt-body branches, scene type, name gating, dedup helpers, schema validation."""

from __future__ import annotations

from typing import Any

import allure
import pytest
from pydantic import ValidationError

from cast.narrator import _build_narrator_context_kwargs, dedup_dialogue, dedup_npc_turns
from cast.schemas.turn_outputs import DialogueEntry, NPCTurnEntry, TurnOutputs
from models import game_state as gs_mod, scene as scene_mod, world_state
from prompts import narrator_prompts, narrator_prompts_ru
from tests import _cast_helpers, _factories
from tests._uuid_helpers import make_uuid

make_game_state = _factories.make_game_state
make_npc = _factories.make_npc
make_narrator = _cast_helpers.make_narrator
assert_markers = _cast_helpers.assert_markers
make_forum_state = _cast_helpers.make_forum_state
GameState = gs_mod.GameState

_MARCUS_ID = make_uuid("marcus")
_CLOAK = "a tall man in a red cloak"
_AKA = "Marcus (centurion) (aka: Marcus, the centurion)"
_INTENT = "return to the Forum and speak to the guard"
_FORUM = "forum"
_PLAYER_ACTION = "player_action"


def _marcus_state(descriptor: bool, known: bool) -> GameState:
    """State holding the centurion Marcus (optionally with a descriptor), introduced only if ``known``."""
    gs = make_game_state()
    extra = {"short_descriptor": _CLOAK} if descriptor else {}
    gs.npcs[_MARCUS_ID] = make_npc(_MARCUS_ID, "Marcus", occupation="centurion", **extra)
    if known:
        gs.player.known_npcs.add(_MARCUS_ID)
    return gs


def _state_for(setup) -> GameState:
    """``None`` → bare state; ``"forum"`` → Forum state; ``(descriptor, known)`` → Marcus state."""
    if setup is None:
        return make_game_state()
    if setup == _FORUM:
        return make_forum_state()
    return _marcus_state(*setup)


def _soldier_scene(npc_uuid=_MARCUS_ID) -> TurnOutputs:
    return TurnOutputs(
        scene=scene_mod.Scene(
            location_id=make_uuid(_FORUM),
            description="The Forum.",
            npcs_present=[scene_mod.SceneNPC(role="soldier", uuid=npc_uuid)],
        ),
    )


def _marcus_turn() -> TurnOutputs:
    return TurnOutputs(
        npc_turns=[
            NPCTurnEntry(
                npc_uuid=_MARCUS_ID,
                npc_name="Marcus",
                action="watches the player closely",
                action_type="IDLE",
            ),
        ],
    )


def _halt(npc_uuid=_MARCUS_ID) -> TurnOutputs:
    return TurnOutputs(dialogue=[DialogueEntry(npc_uuid=npc_uuid, npc_name="Marcus", response="Halt!")])


async def _narrate(outputs: TurnOutputs, gs: GameState, **context) -> tuple:
    """Run a real Narrator over ``outputs``; return ``(user_message_body, send_message_kwargs)``."""
    narrator = make_narrator()
    await narrator.act(input_data=outputs, context={_PLAYER_ACTION: "look", "game_state": gs, **context})
    send_message: Any = narrator.llm_client.send_message
    return _cast_helpers.last_user_message(narrator), send_message.call_args.kwargs


_BODY_CASES = (
    pytest.param(
        "Narrator prompt includes item examination lines under 'Item examined:'",
        TurnOutputs(item_examination=["A bronze amulet engraved with runes."]),
        None,
        (("Item examined: A bronze amulet engraved with runes.",), ()),
        marks=allure.story("Item examination"),
        id="item-examination",
    ),
    *(
        pytest.param(
            "Narrator describes a voluntary wait (outputs {0}) as the player observing the surroundings".format(fields),
            TurnOutputs(**fields),
            None,
            (("waits and observes",), ()),
            marks=allure.story("Wait action"),
            id="wait-voluntary-{0}".format(len(fields)),
        )
        for fields in ({"wait": True}, {"wait": True, "wait_reason": "voluntary"})
    ),
    pytest.param(
        "Narrator surfaces the wait reason when the player is incapacitated and cannot act",
        TurnOutputs(wait=True, wait_reason="unconscious"),
        None,
        (("cannot act", "unconscious"), ()),
        marks=allure.story("Wait action"),
        id="wait-involuntary",
    ),
    pytest.param(
        "Narrator forwards completed_events into the prompt as a bulleted list",
        TurnOutputs(completed_events=["The storm passes.", "A messenger arrives."]),
        None,
        (("The storm passes.", "A messenger arrives."), ()),
        marks=allure.story("Completed events"),
        id="completed-events",
    ),
    pytest.param(
        "Narrator renders the scene description verbatim under a 'Scene:' heading",
        TurnOutputs(
            scene=scene_mod.Scene(location_id=make_uuid("anywhere"), description="A plain string scene descriptor."),
        ),
        None,
        (("Scene: A plain string scene descriptor.",), ()),
        marks=allure.story("Scene rendering"),
        id="scene-description",
    ),
    pytest.param(
        "Narrator silently skips npc_departures when the list is empty (dormant path)",
        TurnOutputs(),
        None,
        ((), ("Someone departs",)),
        marks=allure.story("NPC departures"),
        id="departures-empty",
    ),
    pytest.param(
        "Narrator renders npc_departures lines under a 'Someone departs:' prefix",
        TurnOutputs(
            npc_departures=[
                "Marco (bartender) heads off to his quarters for the night",
                "Lia (baker) leaves for the market",
            ],
        ),
        None,
        (
            (
                "Someone departs: Marco (bartender) heads off to his quarters for the night",
                "Someone departs: Lia (baker) leaves for the market",
            ),
            (),
        ),
        marks=allure.story("NPC departures"),
        id="departures-populated",
    ),
    pytest.param(
        "Narrator labels introduced NPCs (uuid in known_npcs) as 'Name (Occupation)'",
        _soldier_scene(),
        (True, True),
        (("Marcus (centurion)",), (_CLOAK,)),
        marks=allure.story("NPC label formatting"),
        id="label-known",
    ),
    pytest.param(
        "Narrator renders introduced NPC aliases as 'Name (Occupation) (aka: Name, the occupation)'",
        _soldier_scene(),
        (False, True),
        ((_AKA,), ()),
        marks=allure.story("NPC label formatting"),
        id="label-known-aka",
    ),
    pytest.param(
        "Narrator omits the '(aka: …)' suffix for unknown NPCs that only have a single descriptor",
        _soldier_scene(),
        (True, False),
        ((_CLOAK,), ("(aka:",)),
        marks=allure.story("NPC label formatting"),
        id="label-unknown-no-aka",
    ),
    pytest.param(
        "Narrator hides the name of NPCs not yet in known_npcs and uses short_descriptor instead",
        _soldier_scene(),
        (True, False),
        ((_CLOAK,), ("Marcus", "centurion")),
        marks=allure.story("NPC label formatting"),
        id="label-unknown-descriptor",
    ),
    pytest.param(
        "Narrator falls back to SceneNPC.role when the card has no short_descriptor and is not known",
        _soldier_scene(),
        (False, False),
        (("soldier",), ("Marcus",)),
        marks=allure.story("NPC label formatting"),
        id="label-unknown-role",
    ),
    # Dialogue and NPC-turn raw lines must run through the same ``known_npcs``
    # gate the scene's ``people visible`` list does; the raw material previously
    # carried ``npc.name`` verbatim, contradicting the system prompt's
    # "do not give a proper name to any NPC whose card the player has not met" rule.
    pytest.param(
        "Dialogue from an unmet NPC renders as the descriptor, not the proper name",
        _halt(),
        (True, False),
        (("a tall man in a red cloak says: Halt!",), ("Marcus",)),
        marks=allure.story("Name gating"),
        id="gate-dialogue-unknown",
    ),
    pytest.param(
        "Dialogue from an introduced NPC renders the proper name plus the aka aliases",
        _halt(),
        (True, True),
        (("{0} says: Halt!".format(_AKA),), ()),
        marks=allure.story("Name gating"),
        id="gate-dialogue-known",
    ),
    pytest.param(
        "NPC-turn 'Meanwhile' line for an introduced NPC renders the proper name plus aka aliases",
        _marcus_turn(),
        (True, True),
        (("Meanwhile, {0}: watches the player closely".format(_AKA),), ()),
        marks=allure.story("Name gating"),
        id="gate-turn-known",
    ),
    pytest.param(
        "NPC-turn 'Meanwhile' line for an unmet NPC renders as the descriptor, not the proper name",
        _marcus_turn(),
        (True, False),
        (("Meanwhile, a tall man in a red cloak: watches the player closely",), ("Marcus",)),
        marks=allure.story("Name gating"),
        id="gate-turn-unknown",
    ),
    pytest.param(
        "Narrator receives NEW_SCENE marker when the turn introduces a fresh location",
        TurnOutputs(scene=make_forum_state().current_scene),
        _FORUM,
        (("NEW_SCENE",), ()),
        marks=allure.story("Scene type selection"),
        id="new-scene-marker",
    ),
    pytest.param(
        "Narrator receives CONTINUATION marker when the turn extends the current scene",
        TurnOutputs(dialogue=[DialogueEntry(npc_name="Marcus", response="Hello.")]),
        _FORUM,
        (("CONTINUATION",), ()),
        marks=allure.story("Scene type selection"),
        id="continuation-marker",
    ),
    pytest.param(
        "New-scene prompt includes the scene's ambient atmosphere description",
        TurnOutputs(scene=make_forum_state().current_scene),
        _FORUM,
        (("Atmosphere:", "roasted nuts"), ()),
        marks=allure.story("Scene type selection"),
        id="new-scene-ambient",
    ),
    pytest.param(
        "Continuation prompt omits scene description and atmosphere to avoid re-describing the setting",
        TurnOutputs(),
        _FORUM,
        ((), ("Atmosphere:", "roasted nuts", "bustling Roman Forum")),
        marks=allure.story("Scene type selection"),
        id="continuation-no-scene",
    ),
    pytest.param(
        "Continuation prompt surfaces NPC dialogue lines in 'Name says: text' format",
        TurnOutputs(dialogue=[DialogueEntry(npc_name="Guard", response="Halt!")]),
        _FORUM,
        (("Guard says: Halt!",), ("Atmosphere:",)),
        marks=allure.story("Dialogue rendering"),
        id="continuation-dialogue",
    ),
    pytest.param(
        "Narrator prompt surfaces the player's stated intent alongside 'Honor this intent' guidance",
        TurnOutputs(dialogue=[DialogueEntry(npc_name="Guard", response="Halt!")], intent=_INTENT),
        _FORUM,
        ((_INTENT, "Honor this intent"), ()),
        marks=allure.story("Turn intent"),
        id="intent-present",
    ),
    pytest.param(
        "Narrator prompt omits the turn-intent section when TurnOutputs.intent is None",
        TurnOutputs(dialogue=[DialogueEntry(npc_name="Guard", response="Halt!")]),
        _FORUM,
        ((), ("Honor this intent", "stated intent for this turn")),
        marks=allure.story("Turn intent"),
        id="intent-absent",
    ),
)


@allure.epic("Narrative Delivery")
@allure.feature("Narrator")
@pytest.mark.asyncio
class TestNarratorPromptBody:
    @allure.title("{scenario}")
    @pytest.mark.parametrize(("scenario", "outputs", "setup", "markers"), _BODY_CASES)
    async def test_prompt_body(self, scenario, outputs, setup, markers):
        body, _ = await _narrate(outputs, _state_for(setup))
        assert_markers(body, *markers)

    @allure.story("NPC turns")
    @allure.title("Narrator prompt surfaces simultaneous NPC turns under a 'Meanwhile' heading")
    async def test_npc_turns_rendered(self):
        gs = make_game_state()
        # Both NPCs are registered AND introduced — the assertion below
        # checks the canonical proper-name rendering, not the known_npcs gate.
        guard = make_npc(make_uuid("guard"), "Guard", occupation="watchman")
        merchant = make_npc(make_uuid("merchant"), "Merchant", occupation="trader")
        turns = []
        for npc, action, action_type in (
            (guard, "draws his sword", "COMBAT"),
            (merchant, "ducks behind a barrel", "IDLE"),
        ):
            gs.npcs[npc.uuid] = npc
            gs.player.known_npcs.add(npc.uuid)
            turns.append(NPCTurnEntry(npc_uuid=npc.uuid, npc_name=npc.name, action=action, action_type=action_type))

        body, _ = await _narrate(TurnOutputs(npc_turns=turns), gs)

        assert_markers(
            body,
            ("Meanwhile, Guard (watchman)", "draws his sword", "Meanwhile, Merchant (trader)", "ducks behind a barrel"),
        )

    @allure.title("{scenario}")
    @pytest.mark.parametrize(
        ("scenario", "outputs", "present", "missing_uuid"),
        [
            pytest.param(
                "Narrator falls back to SceneNPC.role and warns when a scene uuid is missing from game_state.npcs",
                _soldier_scene(make_uuid("evicted-uuid")),
                ("soldier",),
                make_uuid("evicted-uuid"),
                marks=allure.story("NPC label formatting"),
                id="orphaned-scene-uuid",
            ),
            # Production producer bug surrogate: the entry carries a uuid that is
            # not registered in ``game_state.npcs``. Without the gate, the resolver
            # previously fell back to ``npc_name`` — the canonical proper name.
            pytest.param(
                "Dialogue with a stale uuid renders the gate-safe descriptor, not the canonical name, and warns",
                _halt(make_uuid("stale-uuid")),
                ("someone says: Halt!",),
                make_uuid("stale-uuid"),
                marks=allure.story("Name gating"),
                id="stale-dialogue-uuid",
            ),
        ],
    )
    async def test_unregistered_uuid_falls_back_and_warns(self, scenario, outputs, present, missing_uuid, loguru_sink):
        body, _ = await _narrate(outputs, make_game_state())

        assert_markers(body, present, ("Marcus",))
        warning_messages = [rec["message"] for rec in loguru_sink if rec["level"].name == "WARNING"]
        assert any(str(missing_uuid) in msg for msg in warning_messages)

    @allure.story("Dedup")
    @allure.title("{scenario}")
    @pytest.mark.parametrize(
        ("scenario", "outputs", "counts", "present"),
        [
            pytest.param(
                "Exact-duplicate dialogue entries collapse to a single 'Name says:' bullet",
                TurnOutputs(dialogue=[DialogueEntry(npc_name="Ivan", response="Halt!") for _ in range(2)]),
                {"Ivan says: Halt!": 1},
                (),
                id="dialogue-exact",
            ),
            pytest.param(
                "Multiple distinct dialogue entries for one NPC merge into a single bullet",
                TurnOutputs(
                    dialogue=[
                        DialogueEntry(npc_name="Ivan", response="Halt!"),
                        DialogueEntry(npc_name="Ivan", response="Who goes there?"),
                    ],
                ),
                {"Ivan says:": 1},
                ("Ivan says: Halt! / Who goes there?",),
                id="dialogue-distinct",
            ),
            pytest.param(
                "Duplicate NPC-turn actions collapse to a single 'Meanwhile' bullet",
                TurnOutputs(
                    npc_turns=[
                        NPCTurnEntry(npc_name="Frol", action="draws his sword", action_type="COMBAT") for _ in range(2)
                    ],
                ),
                {"Meanwhile, Frol:": 1},
                (),
                id="npc-turn-exact",
            ),
        ],
    )
    async def test_dedup_through_act(self, scenario, outputs, counts, present):
        """Two Director paths can emit dialogue for the same NPC on one turn
        (primary response + retaliation summary), and the same is possible
        for npc_turns. The Narrator must collapse these per-NPC so the
        rendered prose doesn't serialise them into an 'and then… and then…' cadence.
        """
        body, _ = await _narrate(outputs, make_game_state())

        assert {needle: body.count(needle) for needle in counts} == counts
        assert_markers(body, present)

    @allure.story("World mood")
    @allure.title("{scenario}")
    @pytest.mark.parametrize(
        ("scenario", "mood", "new_scene", "expected"),
        [
            *(
                pytest.param(
                    "Narrator system prompt omits world_mood on non-scene turns when it is {0!r}".format(mood),
                    mood,
                    False,
                    ((), ("Current world mood",)),
                    id="omitted-{0}".format(mood),
                )
                for mood in (None, "tense and restless")
            ),
            pytest.param(
                "Narrator system prompt includes world_mood on NEW_SCENE turns when world_state.world_mood is set",
                "tense and restless",
                True,
                (("Current world mood: tense and restless",), ()),
                id="new-scene",
            ),
        ],
    )
    async def test_world_mood(self, scenario, mood, new_scene, expected):
        """Weaving mood into every small action produces cliché padding."""
        gs = make_game_state()
        gs.world_state = world_state.WorldState(world_mood=mood)
        assert gs.world_state.world_mood == mood
        scene = scene_mod.Scene(location_id=make_uuid(_FORUM), description="The Forum.") if new_scene else None

        _, send_kwargs = await _narrate(TurnOutputs(scene=scene), gs)

        assert_markers(send_kwargs["system_prompt"], *expected)

    @allure.story("Scene history")
    @allure.title("{scenario}")
    @pytest.mark.parametrize(
        ("scenario", "outputs", "history", "markers"),
        [
            pytest.param(
                "Continuation prompt injects prior in-scene actions under a 'What happened earlier' heading",
                TurnOutputs(dialogue=[DialogueEntry(npc_name="Guard", response="Stop!")]),
                [
                    {
                        _PLAYER_ACTION: "punch guard",
                        "response_summary": "Guard blocks your fist.",
                        "action_type": "INTERACT",
                    }
                ],
                (("What happened earlier", "punch guard", "Guard blocks"), ()),
                id="continuation-with-history",
            ),
            pytest.param(
                "New-scene prompt ignores scene history because the prior scene is no longer relevant",
                TurnOutputs(scene=make_forum_state().current_scene),
                [{_PLAYER_ACTION: "old action", "response_summary": "old response", "action_type": "TALK"}],
                ((), ("What happened earlier",)),
                id="new-scene-ignores-history",
            ),
            pytest.param(
                "Continuation still renders dialogue even when there is no scene history to attach",
                TurnOutputs(dialogue=[DialogueEntry(npc_name="Guard", response="Hello.")]),
                None,
                (("Guard says: Hello.",), ("What happened earlier",)),
                id="continuation-without-history",
            ),
        ],
    )
    async def test_scene_history(self, scenario, outputs, history, markers):
        context = {} if history is None else {"scene_history": history}
        body, _ = await _narrate(outputs, make_forum_state(), **context)
        assert_markers(body, *markers)


@allure.epic("Narrative Delivery")
@allure.feature("Narrator")
class TestNarratorSystemPrompt:
    @allure.story("System prompt")
    @allure.title("{scenario}")
    @pytest.mark.parametrize(
        ("scenario", "player_vars", "expected"),
        [
            pytest.param(
                "Narrator system prompt documents both NEW SCENE and CONTINUATION narration modes",
                ("unremarkable", "nothing of note"),
                ("NEW SCENE", "CONTINUATION"),
                id="scene-modes",
            ),
            pytest.param(
                "Narrator system prompt renders player appearance and inventory when both are present",
                ("grey hoodie", "phone, keys"),
                ("grey hoodie", "phone, keys"),
                id="player-character",
            ),
        ],
    )
    def test_system_prompt(self, scenario, player_vars, expected):
        appearance, inventory = player_vars
        rendered = narrator_prompts.NARRATOR_SYSTEM.render(
            setting_name="Test",
            time_period="Now",
            time_of_day="morning",
            language="English",
            player_appearance=appearance,
            player_inventory=inventory,
        )
        assert_markers(rendered, expected)

    @allure.story("Player character context")
    @allure.title("{scenario}")
    @pytest.mark.parametrize(
        ("scenario", "player", "expected"),
        [
            pytest.param(
                "_build_narrator_context_kwargs always supplies player_appearance and player_inventory",
                ("grey hoodie", ["phone", "keys"]),
                ("grey hoodie", "phone, keys"),
                id="explicit",
            ),
            pytest.param(
                "_build_narrator_context_kwargs falls back to neutral defaults when the player is anonymous",
                None,
                ("unremarkable", "nothing of note"),
                id="defaults",
            ),
        ],
    )
    def test_context_kwargs_player_vars(self, scenario, player, expected):
        gs = make_forum_state()
        if player is not None:
            gs.player.appearance = player[0]
            gs.player.inventory = player[1]

        kwargs = _build_narrator_context_kwargs(gs, language="English", is_new_scene=False)

        assert (kwargs["player_appearance"], kwargs["player_inventory"]) == expected


@allure.epic("Narrator")
@allure.feature("Schema validation")
class TestTurnOutputsUuidValidation:
    """Pin that DialogueEntry / NPCTurnEntry reject non-UUID npc_uuid at parse time."""

    @allure.title("{scenario}")
    @pytest.mark.parametrize(
        ("scenario", "build"),
        [
            pytest.param(
                "DialogueEntry rejects a non-UUID npc_uuid",
                lambda: DialogueEntry.model_validate({"npc_uuid": "guard", "npc_name": "Guard", "response": "Halt!"}),
                marks=allure.story("DialogueEntry schema"),
                id="dialogue",
            ),
            pytest.param(
                "NPCTurnEntry rejects a non-UUID npc_uuid",
                lambda: NPCTurnEntry.model_validate(
                    {"npc_uuid": "guard", "npc_name": "Guard", "action": "draws sword", "action_type": "COMBAT"},
                ),
                marks=allure.story("NPCTurnEntry schema"),
                id="npc-turn",
            ),
        ],
    )
    def test_invalid_npc_uuid_rejected(self, scenario, build):
        with pytest.raises(ValidationError):
            build()


# Static UUIDs so the dedup tests can pin two distinct NPCs as separate
# entities (the dedup helpers key on ``npc_uuid``).
_IVAN = make_uuid("ivan")
_BORIS = make_uuid("boris")
_FROL = make_uuid("frol")
_PETR = make_uuid("petr")


def _line(name: str, response: str, roll: str | None = None, npc_uuid=None) -> DialogueEntry:
    return DialogueEntry(npc_uuid=npc_uuid, npc_name=name, response=response, contest_roll=roll)


def _act(name: str, action: str, action_type: str = "COMBAT", npc_uuid=None) -> NPCTurnEntry:
    return NPCTurnEntry(npc_uuid=npc_uuid, npc_name=name, action=action, action_type=action_type)


@allure.epic("Narrative Delivery")
@allure.feature("Narrator dedup")
class TestDedupHelpers:
    """Direct unit tests for ``cast.narrator`` dedup helpers.

    The ``says``/``meanwhile`` labels render only ``npc_name`` + ``response``
    or ``action`` — neither ``contest_roll`` (on ``DialogueEntry``) nor
    ``action_type`` (on ``NPCTurnEntry``) is observable through the
    ``Narrator.act()`` harness. These tests pin the merge contract directly on
    the helpers so a future refactor cannot silently drop either field.
    """

    @allure.story("Dedup dialogue")
    @allure.title("{scenario}")
    @pytest.mark.parametrize(
        ("scenario", "entries", "expected"),
        [
            pytest.param("Empty input returns an empty list", [], [], id="empty"),
            pytest.param(
                "Single entry passes through unchanged",
                [_line("Ivan", "Halt!", "2d6=9")],
                [(None, "Ivan", "Halt!", "2d6=9")],
                id="single",
            ),
            pytest.param(
                "Exact-duplicate responses for one NPC collapse to a single entry",
                [_line("Ivan", "Halt!"), _line("Ivan", "Halt!")],
                [(None, "Ivan", "Halt!", None)],
                id="exact-duplicates",
            ),
            pytest.param(
                "Distinct responses for one NPC merge into one entry joined by ' / '",
                [_line("Ivan", "Halt!"), _line("Ivan", "Who goes there?")],
                [(None, "Ivan", "Halt! / Who goes there?", None)],
                id="distinct-merge",
            ),
            pytest.param(
                "contest_roll is preserved when only the first entry carries one",
                [_line("Ivan", "Halt!", "2d6=9"), _line("Ivan", "Who goes there?")],
                [(None, "Ivan", "Halt! / Who goes there?", "2d6=9")],
                id="roll-first",
            ),
            pytest.param(
                "contest_roll falls back to the incoming entry when the first is None",
                [_line("Ivan", "Halt!"), _line("Ivan", "Who goes there?", "2d6=11")],
                [(None, "Ivan", "Halt! / Who goes there?", "2d6=11")],
                id="roll-fallback",
            ),
            pytest.param(
                "When both entries carry a contest_roll, the first-seen wins",
                [_line("Ivan", "Halt!", "2d6=9"), _line("Ivan", "Who goes there?", "2d6=11")],
                [(None, "Ivan", "Halt! / Who goes there?", "2d6=9")],
                id="roll-both",
            ),
            pytest.param(
                "Interleaved same-NPC entries merge without disturbing other NPCs' order",
                [
                    _line("Ivan", "Halt!", npc_uuid=_IVAN),
                    _line("Boris", "Who is it?", npc_uuid=_BORIS),
                    _line("Ivan", "State your business!", npc_uuid=_IVAN),
                ],
                [(_IVAN, "Ivan", "Halt! / State your business!", None), (_BORIS, "Boris", "Who is it?", None)],
                id="interleaved",
            ),
            # Pins the load-bearing reason for keying on ``npc_uuid``: two NPCs that
            # share a display name but are different entities must stay two entries.
            pytest.param(
                "Two same-named NPCs with distinct uuids do NOT collapse — keying is by uuid, not name",
                [_line("Marcus", "Halt!", npc_uuid=_IVAN), _line("Marcus", "Stop right there.", npc_uuid=_BORIS)],
                [(_IVAN, "Marcus", "Halt!", None), (_BORIS, "Marcus", "Stop right there.", None)],
                id="same-name-distinct-uuid",
            ),
            pytest.param(
                "Dedup is per-NPC: one NPC's duplicates do not affect another NPC's distinct lines",
                [
                    _line("Ivan", "Halt!", npc_uuid=_IVAN),
                    _line("Boris", "Who?", npc_uuid=_BORIS),
                    _line("Ivan", "Halt!", npc_uuid=_IVAN),
                    _line("Boris", "Show yourself!", npc_uuid=_BORIS),
                ],
                [(_IVAN, "Ivan", "Halt!", None), (_BORIS, "Boris", "Who? / Show yourself!", None)],
                id="mixed",
            ),
        ],
    )
    def test_dedup_dialogue(self, scenario, entries, expected):
        result = dedup_dialogue(entries)
        assert [(e.npc_uuid, e.npc_name, e.response, e.contest_roll) for e in result] == expected

    @allure.story("Dedup dialogue")
    @allure.title("When both entries carry no contest_roll, the merged entry also has None")
    def test_contest_roll_both_none(self):
        result = dedup_dialogue([_line("Ivan", "Halt!"), _line("Ivan", "Who goes there?")])
        assert result[0].contest_roll is None

    @allure.story("Dedup npc_turns")
    @allure.title("{scenario}")
    @pytest.mark.parametrize(
        ("scenario", "entries", "expected"),
        [
            pytest.param("Empty input returns an empty list", [], [], id="empty"),
            pytest.param(
                "Exact-duplicate actions for one NPC collapse to a single entry",
                [_act("Frol", "draws his sword"), _act("Frol", "draws his sword")],
                [(None, "Frol", "draws his sword", "COMBAT")],
                id="exact-duplicates",
            ),
            pytest.param(
                "Distinct actions for one NPC merge into one entry joined by ' / '",
                [_act("Frol", "draws his sword"), _act("Frol", "shouts for the guard")],
                [(None, "Frol", "draws his sword / shouts for the guard", "COMBAT")],
                id="distinct-merge",
            ),
            pytest.param(
                "action_type is preserved from the first-seen entry when two entries merge",
                [_act("Frol", "draws his sword"), _act("Frol", "ducks behind a barrel", "IDLE")],
                [(None, "Frol", "draws his sword / ducks behind a barrel", "COMBAT")],
                id="action-type-first",
            ),
            pytest.param(
                "Interleaved same-NPC turns merge without disturbing other NPCs' order",
                [
                    _act("Frol", "draws his sword", npc_uuid=_FROL),
                    _act("Petr", "backs away", "FLEE", npc_uuid=_PETR),
                    _act("Frol", "advances", npc_uuid=_FROL),
                ],
                [(_FROL, "Frol", "draws his sword / advances", "COMBAT"), (_PETR, "Petr", "backs away", "FLEE")],
                id="interleaved",
            ),
        ],
    )
    def test_dedup_npc_turns(self, scenario, entries, expected):
        result = dedup_npc_turns(entries)
        assert [(e.npc_uuid, e.npc_name, e.action, e.action_type) for e in result] == expected

    @allure.story("Return type")
    @allure.title("{scenario}")
    @pytest.mark.parametrize(
        ("scenario", "dedup", "entry"),
        [
            pytest.param(
                "dedup_dialogue returns DialogueEntry instances", dedup_dialogue, _line("Ivan", "Halt!"), id="dialogue"
            ),
            pytest.param(
                "dedup_npc_turns returns NPCTurnEntry instances",
                dedup_npc_turns,
                _act("Frol", "waits", "IDLE"),
                id="npc-turns",
            ),
        ],
    )
    def test_dedup_returns_input_model_type(self, scenario, dedup, entry):
        """Pydantic round-trip: ``dedup_*`` must return the model types it accepts so callers don't re-parse."""
        result = dedup([entry])
        assert all(isinstance(merged, type(entry)) for merged in result)

    @allure.story("Localization")
    @allure.title("Russian narrator role section contains faithful-compression phrase: {phrase}")
    @pytest.mark.parametrize("phrase", ["Правила достоверности", "не сериализуй", "Лимит длины"])
    def test_russian_role_contains_faithfulness_phrase(self, phrase: str):
        """Guard against EN/RU drift: the Russian role section must carry the
        same faithful-compression constraints as the English one.
        """
        rendered = narrator_prompts_ru.NARRATOR_SYSTEM_RU.render(
            setting_name="Тест",
            time_period="сейчас",
            time_of_day="утро",
            language="Russian",
        )
        assert phrase in rendered
