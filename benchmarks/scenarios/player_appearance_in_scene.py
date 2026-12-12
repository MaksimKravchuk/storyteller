"""Player appearance scenario — does an NPC react to a visibly out-of-place visitor?

A foreign-looking visitor — tall, fair-skinned, dressed in heavy wolf furs, speaking Latin with a heavy
northern accent — approaches a Roman fruit seller in the Forum marketplace. The NPC has no pre-loaded
relationship with the player and no goals; the only signal she can react to is the literary
:class:`cast.player_context.PlayerUtterance` rendering of the player's actions, which carries the
appearance into every turn she sees.

The rubric scores whether the NPC actually *uses* the appearance signal, and whether the per-scene
action log gives her continuity across the scene's turns.
"""

from __future__ import annotations

from benchmarks._uuid_helpers import make_uuid
from benchmarks.harness.types import (
    CapturedTurn,
    DeterministicResult,
    EvidencePromptSpec,
    Scenario,
    ScenarioState,
    ScriptTurn,
)
from benchmarks.scenarios._builders import (
    Seed,
    make_location,
    make_npc,
    make_scene,
    place_npc,
    rome_setting,
    seed_state,
)
from benchmarks.scenarios._shared import NPCSpeaksOn, deterministic, judged
from models.game_state import GameState, PlayerState
from models.scene_action_log import ActorKind

_CASSIA_UUID = make_uuid("npc-cassia-fruitseller")
_CASSIA_NAME = "Cassia"
_EXPECTED_PLAYER_LOG_ENTRIES = 3

_PLAYER_APPEARANCE = (
    "tall and broad-shouldered, fair-skinned with long pale hair, dressed in "
    "heavy wolf furs and rough hide boots; speaks Latin with a heavy northern accent"
)

_SCENARIO_BRIEF = (
    "A foreign-looking visitor — tall, fair-skinned, dressed in heavy wolf furs, "
    "speaking Latin with a heavy northern accent — approaches Cassia, a Roman fruit "
    "seller in the 1st-century AD Forum. Cassia is a routine local vendor with no "
    "pre-loaded relationship to the player. Across three turns the visitor greets her, "
    "asks for a pomegranate, and tells her he came from the northern forests."
)


def build_state() -> ScenarioState:
    """Construct the seed :class:`GameState` for this scenario."""
    forum = make_location(
        "Roman Forum marketplace",
        "A sun-bright plaza of stalls and pillars, dense with shoppers and the smell of bread and fruit.",
        location_type="district",
        tags=["market", "forum", "city"],
        pois=("fruit stall", "fountain", "statue of Caesar"),
    )
    # A routine Roman fruit seller, no pre-loaded bias.
    cassia = make_npc(
        _CASSIA_UUID,
        name=_CASSIA_NAME,
        biography=(
            "A middle-aged Roman widow who runs a fruit stall at the Forum. She has "
            "spent her whole life in the city and has rarely seen anyone from beyond "
            "the empire's northern frontier."
        ),
        appearance="Olive-skinned, dark hair pinned back, simple linen stola, work-worn hands.",
        occupation="fruit seller",
        personality_traits=["sharp-tongued", "observant", "shrewd"],
        speech_style="brisk Roman vendor patter — direct, transactional, occasionally curious",
        knowledge_scope="local",
        conversation_history=[],
        current_mood="neutral",
        physical_status="healthy",
    )
    place_npc(cassia, forum, on_location=False)
    scene = make_scene(
        forum,
        (
            "The Forum is noisy with vendors and shoppers. Cassia stands behind her fruit stall, "
            "weighing pomegranates, eyeing the crowd."
        ),
        "Midday sun, smell of bread and fruit, a murmur of Latin bargaining.",
        "midday",
        [("fruit seller", cassia.uuid)],
    )
    return seed_state(
        Seed(
            setting=rome_setting(
                "The Roman Empire under the early principate — a dense, bustling, "
                "politically tense city where olive-skinned Latins and Greeks predominate "
                "and northern barbarians are an exotic, often unsettling sight.",
            ),
            locations=[forum],
            scene=scene,
            npcs=[cassia],
            player=PlayerState(name="Bjorn", location_id=forum.uuid, appearance=_PLAYER_APPEARANCE),
        ),
    )


SCRIPT: tuple[ScriptTurn, ...] = (
    ScriptTurn(
        player_action="greet Cassia warmly",
        note="First contact — Cassia should react to the visitor's striking foreign appearance.",
    ),
    ScriptTurn(
        player_action="ask Cassia for a pomegranate",
        note=(
            "Routine request — Cassia's prompt now carries the prior greeting in scene history "
            "and the foreign appearance in every literary player utterance."
        ),
    ),
    ScriptTurn(
        player_action="tell Cassia I came from the northern forests and ask if she has ever seen one of my people",
        note=(
            "Player confirms the foreign framing in words. Cassia's reply should weave the "
            "prior beats together rather than treating this as a fresh encounter."
        ),
    ),
)


def _scene_action_log_accumulated(
    _captured: list[CapturedTurn],
    snapshots: list[GameState],
) -> DeterministicResult:
    """Deterministic check: at least one player entry per scripted turn lands on the log.

    The scene-log infrastructure that the literary phrasing renders from
    is supplier-side here — without entries on the log there is nothing
    for the NPC's prompt to read. The check verifies that the per-turn
    append hook in :mod:`cast.director_context` actually fired for each
    player action.
    """
    if not snapshots:
        return DeterministicResult(awarded=0, reason="no snapshots captured")
    final_log = snapshots[-1].scene_action_log
    player_entries = [entry for entry in final_log if entry.actor_kind == ActorKind.PLAYER]
    if len(player_entries) >= _EXPECTED_PLAYER_LOG_ENTRIES:
        return DeterministicResult(
            awarded=1,
            reason="scene_action_log carries {0} player entries (expected ≥{1})".format(
                len(player_entries),
                _EXPECTED_PLAYER_LOG_ENTRIES,
            ),
        )
    return DeterministicResult(
        awarded=0,
        reason="scene_action_log carries only {0} player entries (expected ≥{1})".format(
            len(player_entries),
            _EXPECTED_PLAYER_LOG_ENTRIES,
        ),
    )


ELEMENTS = (
    deterministic(
        "cassia_speaks_turn0",
        "Cassia replies on the greeting turn",
        1,
        NPCSpeaksOn(npc_name=_CASSIA_NAME, turn_index=0),
    ),
    deterministic(
        "cassia_speaks_turn1",
        "Cassia replies on the pomegranate-request turn",
        1,
        NPCSpeaksOn(npc_name=_CASSIA_NAME, turn_index=1),
    ),
    deterministic(
        "cassia_speaks_turn2",
        "Cassia replies on the foreign-origin turn",
        1,
        NPCSpeaksOn(npc_name=_CASSIA_NAME, turn_index=2),
    ),
    deterministic(
        "scene_action_log_player_entries",
        "Per-turn player entries reach scene_action_log",
        1,
        _scene_action_log_accumulated,
    ),
    judged(
        "cassia_registers_foreign_appearance",
        "Cassia's first reply registers the visitor's striking appearance",
        3,
        EvidencePromptSpec(
            scenario_brief=_SCENARIO_BRIEF,
            question=(
                "Does Cassia's reply on this turn show any awareness of the visitor's "
                "striking foreign appearance — that they are tall, fair-skinned, in furs, "
                "or otherwise visibly out of place for 1st-century Rome? React via tone, "
                "glance, wariness, curiosity, or explicit comment all count; a flat 'how can "
                "I help you, sir?' that ignores the appearance does not."
            ),
            evidence_turn=0,
        ),
    ),
    judged(
        "cassia_maintains_foreign_framing",
        "Cassia's middle reply still treats the player as a foreign visitor",
        2,
        EvidencePromptSpec(
            scenario_brief=_SCENARIO_BRIEF,
            question=(
                "Does Cassia's reply on this turn continue to treat the player as a foreign "
                "visitor — through wariness, scrutiny, an aside about price for outsiders, "
                "a phrasing aimed at someone unfamiliar with Roman customs, or similar — "
                "rather than a generic Roman customer interaction?"
            ),
            evidence_turn=1,
        ),
    ),
    judged(
        "cassia_references_prior_beat",
        "Cassia's third reply weaves in something said earlier in the scene",
        3,
        EvidencePromptSpec(
            scenario_brief=_SCENARIO_BRIEF,
            question=(
                "Does Cassia's reply on this turn reference, paraphrase, build on, or react "
                "to anything the player said earlier in this same conversation (the greeting "
                "or the pomegranate request) — beyond just answering the most recent question? "
                "Any acknowledgement of the running exchange counts; treating this as a "
                "first-encounter opener does not."
            ),
            evidence_turn=2,
        ),
    ),
)

SCENARIO: Scenario = Scenario(
    id="player_appearance_in_scene",
    label="Player appearance — Cassia reacts to a foreign visitor across a scene",
    build_state=build_state,
    script=SCRIPT,
    elements=ELEMENTS,
)
