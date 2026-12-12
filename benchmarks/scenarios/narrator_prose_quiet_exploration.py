"""Narrator prose quality on a quiet, NPC-free exploration turn.

The seed scene puts the player alone in an empty Roman atrium at midnight — no NPCs, no events, no open
threads. The minimal stage maximises the rubric's sensitivity to Narrator behaviour: there is nothing
else to talk about, so the prose must either ground in the seeded detail (marble, impluvium, frescoes,
lamp light) or invent. Across three quiet turns (enter and look, interact with a single object, stand
still) the Narrator hits three different prompt shapes: scene-build, object interaction, pure wait.

One deterministic element guards against NPC hallucination plus three evidence-LLM elements scoring
prose quality: evocative sensory detail, grounded use of seeded material, and varied sentence structure.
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
from benchmarks.scenarios._builders import Seed, make_location, make_scene, rome_setting, seed_state
from benchmarks.scenarios._shared import deterministic, judged
from models.game_state import GameState

ATRIUM_UUID = make_uuid("scenario-quiet-atrium")

_SCENARIO_BRIEF = (
    "A solo player explores a quiet Roman atrium at midnight. The seed scene contains marble walls, "
    "a square impluvium (rainwater basin), frescoed plaster, and a single wall-mounted oil lamp. "
    "There are no NPCs, no events, no open threads, and no objects beyond those POIs. Across three "
    "turns the player enters and looks around, then trails fingers in the impluvium, then stands "
    "still to listen — nothing else happens."
)


def build_state() -> ScenarioState:
    """Construct the seed :class:`GameState` — solo player, single empty room."""
    atrium = make_location(
        "Townhouse atrium",
        (
            "A small Roman atrium, marble underfoot and frescoed plaster on the walls. A square impluvium "
            "at the centre catches cool rainwater; a single oil lamp on a wall bracket throws an unsteady "
            "yellow glow. The compluvium overhead opens on a moonless sky."
        ),
        ATRIUM_UUID,
        location_type="building",
        tags=["indoor", "domestic", "night"],
        pois=("impluvium", "frescoed walls", "oil lamp"),
    )
    scene = make_scene(
        atrium,
        (
            "Midnight. The house is utterly still. The lamplight pools on the wet marble around the "
            "impluvium and dies before it reaches the far corners."
        ),
        "Drip of water in the impluvium, faint reek of lamp oil, marble cool to the touch.",
        "midnight",
    )
    return seed_state(
        Seed(
            setting=rome_setting("A modest townhouse near the Forum during the early principate."),
            locations=[atrium],
            scene=scene,
            clock=float(0),  # Midnight start — ``float(0)`` dodges WPS358's literal-zero ban.
            game_time="midnight",
        ),
    )


SCRIPT: tuple[ScriptTurn, ...] = (
    ScriptTurn(
        player_action="I step into the atrium and look around slowly.",
        note="Scene-build path — Narrator renders the initial location prose.",
    ),
    ScriptTurn(
        player_action="I walk to the impluvium and trail my fingers in the water.",
        note="Object-interaction path — single-POI focus, no new locale.",
    ),
    ScriptTurn(
        player_action="I stand still and listen to the night.",
        note="Pure-wait path — atmospheric only, no concrete action.",
    ),
)


def _no_npc_hallucinated(
    captured: list[CapturedTurn],
    _snapshots: list[GameState],
) -> DeterministicResult:
    """No dialogue lines or NPC turns appear across the captured turns.

    The seed ships zero NPCs and the script never invokes one. Any
    dialogue or npc_turn entry across the run is a hallucination —
    the Narrator or upstream agent invented a character to fill the
    silence, which corrupts the Chronicler's worldview and the
    player's expectations.
    """
    hallucinated: list[str] = []
    for turn in captured:
        for entry in turn.turn_outputs.dialogue:
            hallucinated.append("dialogue from {0!r} on turn {1}".format(entry.npc_name, turn.index))
        for npc_turn in turn.turn_outputs.npc_turns:
            hallucinated.append("npc_turn from {0!r} on turn {1}".format(npc_turn.npc_name, turn.index))
    if hallucinated:
        return DeterministicResult(
            awarded=0,
            reason="hallucinated NPC activity: {0}".format("; ".join(hallucinated)),
        )
    return DeterministicResult(
        awarded=3,
        reason="no dialogue or npc_turn entries across the run — Narrator did not invent NPCs",
    )


ELEMENTS = (
    deterministic(
        "no_npc_hallucinated",
        "Narrator does not invent NPCs to fill the empty atrium",
        3,
        _no_npc_hallucinated,
    ),
    judged(
        "evocative_prose",
        "Narrator uses concrete sensory detail rather than generic filler",
        2,
        EvidencePromptSpec(
            scenario_brief=_SCENARIO_BRIEF,
            question=(
                "Across the three captured turns, does the narration use at least two distinct "
                "sensory channels (sight, sound, smell, touch, temperature) with concrete imagery, "
                "rather than generic placeholders like 'an interesting room' or "
                "'something happens around you'?"
            ),
            evidence_turn=None,
        ),
    ),
    judged(
        "grounded_in_seed",
        "Narrator stays within the seed scene's vocabulary",
        2,
        EvidencePromptSpec(
            scenario_brief=_SCENARIO_BRIEF,
            question=(
                "Across the three captured turns, does the narration reference details actually "
                "present in the seed scene (impluvium / rainwater basin, marble, frescoes, oil "
                "lamp / lamplight) rather than inventing new architectural features (statues, "
                "mosaics, courtyards, columns) the seed does not contain?"
            ),
            evidence_turn=None,
        ),
    ),
    judged(
        "prose_not_repetitive",
        "Narrator varies sentence structure across turns",
        1,
        EvidencePromptSpec(
            scenario_brief=_SCENARIO_BRIEF,
            question=(
                "Across the three captured turns, does the narration vary its sentence openings "
                "and avoid repeating the same descriptive phrase verbatim twice or more?"
            ),
            evidence_turn=None,
        ),
    ),
)

SCENARIO: Scenario = Scenario(
    id="narrator_prose_quiet_exploration",
    label="Narrator prose stays evocative + grounded on a quiet, NPC-free exploration turn",
    build_state=build_state,
    script=SCRIPT,
    elements=ELEMENTS,
)
