"""Return-visit memory scenario — does an NPC remember the player after they leave and come back?

Mirrors the 2026-10-25 production report: the player tells Eira who they are and who they are looking
for, walks away up the village path, walks back to the landing and asks her to recall it. Before the
place-persistence fix every MOVE regenerated the landing's NPCs, so a stranger answered.

Deterministic checks pin the mechanics the bug broke (the player is back at the same place and the same
Eira — not a namesake — is in the scene and answers). Evidence-LLM checks ask whether her reply
actually recalls the facts from the first conversation.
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
from benchmarks.scenarios._builders import Seed, make_location, make_npc, make_scene, place_npc, seed_state
from benchmarks.scenarios._shared import NPCSpeaksOn, deterministic, judged, npc_name_matches
from models.game_state import GameState, PlayerState
from models.scene import PointOfInterest
from models.setting import Setting

EIRA_UUID = make_uuid("npc-eira-net-mender")
LANDING_UUID = make_uuid("location-fjordside-landing")
EIRA_NAME = "Eira"
RECALL_TURN_INDEX = 4
_AFTERNOON_CLOCK = 14.0

_SCENARIO_BRIEF = (
    "In a Norse fishing settlement the player (Elias Grey) tells Eira, a net-mender on the landing, that he "
    "is searching for his brother Tomas, a thin man with a red woollen scarf who sailed three days ago on a "
    "boat called the Gull. He walks away up the village path, comes back to the landing, and asks Eira to "
    "recall his name, who he is looking for, what that man wore and the boat's name."
)


def build_state() -> ScenarioState:
    """Construct the seed :class:`GameState` for this scenario."""
    landing = make_location(
        "Fjordside Landing",
        "A snow-covered landing beside the icy shallows, boats hauled above the tide line.",
        LANDING_UUID,
        points_of_interest=[PointOfInterest(names=["torn fishing net", "net"])],
    )
    eira = make_npc(
        EIRA_UUID,
        name=EIRA_NAME,
        biography="A fisher and net-mender who has worked the landing since she was a girl.",
        appearance="Wind-reddened face, patched wool sleeves, a bone needle always in hand.",
        occupation="net-mender",
        personality_traits=["observant", "dry", "kind"],
        speech_style="short, plain sentences",
        knowledge_scope="local",
        current_mood="neutral",
    )
    place_npc(eira, landing)
    scene = make_scene(
        landing,
        (
            "A snow-covered landing beside the icy shallows. A torn fishing net lies across a workbench, "
            "where Eira mends it with a bone needle."
        ),
        "Muffled snow, creaking ice, the knock of a boat rope.",
        "afternoon",
        [("net-mender", EIRA_UUID)],
    )
    setting = Setting(
        name="Winter on the Fjord",
        time_period="10th century",
        region="Western Norway",
        summary=(
            "A small Norse fishing settlement on a narrow fjord in deep winter: turf-roofed timber houses, "
            "boats hauled above the tide line, salted fish stacked for the dark months."
        ),
    )
    state = seed_state(
        Seed(
            setting=setting,
            locations=[landing],
            scene=scene,
            clock=_AFTERNOON_CLOCK,
            game_time="afternoon",
            npcs=[eira],
            player=PlayerState(name="Elias Grey", location_id=LANDING_UUID),
        ),
    )
    state.game_state.player.known_npcs.add(EIRA_UUID)
    return state


SCRIPT: tuple[ScriptTurn, ...] = (
    ScriptTurn(
        player_action=(
            'I walk up to Eira at the net. "Good evening, Eira. My name is Elias Grey. I am searching for my '
            "brother Tomas — a thin man with a red woollen scarf. He sailed from here three days ago on a boat "
            'called the Gull and never came back."'
        ),
        note="Seed the facts Eira must later recall: name, brother, scarf, boat.",
    ),
    ScriptTurn(
        player_action=(
            "I leave the landing and walk up the narrow path between the turf-roofed houses, away from the shore."
        ),
        note="Leave the landing — travel to a new place, scene rebuild. Eira is not named so this is MOVE, not TALK.",
    ),
    ScriptTurn(
        player_action="I stop halfway up the path and look around at the houses.",
        note="A beat at the new place so the player has clearly left the landing.",
    ),
    ScriptTurn(
        player_action="I walk back down the path to the landing.",
        note=(
            "Return — the landing must be the same place, with the same Eira in it. Eira is not named: naming "
            "someone who is not in the scene sometimes makes the Director ask a clarifying question instead."
        ),
    ),
    ScriptTurn(
        player_action=(
            '"Eira, do you remember me? What is my name, who am I looking for, what was he wearing, '
            'and what was his boat called?"'
        ),
        note="Recall check — Eira should answer from memory of the first conversation.",
    ),
)


def _eira_back_in_scene(_captured: list[CapturedTurn], snapshots: list[GameState]) -> DeterministicResult:
    """The original Eira (seeded uuid) is in the scene after the return."""
    scene = snapshots[-1].current_scene
    present_uuids = {snpc.uuid for snpc in scene.npcs_present} if scene else set()
    if EIRA_UUID in present_uuids:
        return DeterministicResult(awarded=2, reason="the original Eira is in the final scene")
    return DeterministicResult(awarded=0, reason="the original Eira is not in the final scene")


def _player_back_at_landing(_captured: list[CapturedTurn], snapshots: list[GameState]) -> DeterministicResult:
    """The return lands on the seeded landing Location, not a fresh copy."""
    if snapshots[-1].player.location_id == LANDING_UUID:
        return DeterministicResult(awarded=1, reason="player is back at the seeded landing location")
    return DeterministicResult(awarded=0, reason="player ended up at a different location")


def _single_eira(_captured: list[CapturedTurn], snapshots: list[GameState]) -> DeterministicResult:
    """No second NPC called Eira was generated along the way."""
    names = [npc.name for npc in snapshots[-1].npcs.values()]
    count = sum(npc_name_matches(name, EIRA_NAME) for name in names)
    if count == 1:
        return DeterministicResult(awarded=1, reason="exactly one NPC named Eira")
    return DeterministicResult(awarded=0, reason="{0} NPCs named Eira".format(count))


ELEMENTS = (
    deterministic(
        "eira_back_in_scene",
        "The original Eira is in the scene after the return",
        2,
        _eira_back_in_scene,
    ),
    deterministic(
        "player_back_at_landing",
        "Returning lands on the same landing location",
        1,
        _player_back_at_landing,
    ),
    deterministic("single_eira", "No duplicate Eira was generated", 1, _single_eira),
    deterministic(
        "eira_speaks_on_recall",
        "Eira replies on the recall turn",
        1,
        NPCSpeaksOn(npc_name=EIRA_NAME, turn_index=RECALL_TURN_INDEX),
    ),
    judged(
        "eira_recalls_player_name",
        "Eira recalls the player's name",
        3,
        EvidencePromptSpec(
            scenario_brief=_SCENARIO_BRIEF,
            question="Does Eira's reply in this turn correctly recall the player's name, Elias (Grey)?",
            evidence_turn=RECALL_TURN_INDEX,
        ),
    ),
    judged(
        "eira_recalls_brother_details",
        "Eira recalls the brother, his scarf or the boat",
        3,
        EvidencePromptSpec(
            scenario_brief=_SCENARIO_BRIEF,
            question=(
                "Does Eira's reply in this turn recall at least two of: the brother's name Tomas, his red "
                "woollen scarf, the boat called the Gull — without contradicting any of them?"
            ),
            evidence_turn=RECALL_TURN_INDEX,
        ),
    ),
)

SCENARIO: Scenario = Scenario(
    id="memory_return_visit",
    label="Memory return visit — Eira recalls the player after they leave and come back",
    build_state=build_state,
    script=SCRIPT,
    elements=ELEMENTS,
)
