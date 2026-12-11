"""NPCGenerator role fidelity for two distinctive personas.

The seed puts the player in a small market plaza adjacent to the Temple of Vesta, with one open world
thread that gates the Director toward materialising a blind beggar (who haunts the temple steps) and a
Roman senator (who visits weekly to give alms). The scene ships no NPCs — the first scripted turn
triggers Director→NPCGenerator for the beggar, the third for the senator. The script avoids any line
that would let the Director skip NPCGenerator by re-using an existing scene NPC.

Two deterministic checks confirm the engine actually materialised a beggar-typed and a senator-typed NPC
card by the end of the run, with the requested role surfacing in the card text. Two evidence-LLM checks
then ask the witness panel whether the prose / dialogue surrounding each NPC reads as coherent with the
requested role.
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
    add_open_thread,
    make_location,
    make_scene,
    rome_setting,
    seed_state,
)
from benchmarks.scenarios._shared import EVIDENCE_QUOTE_CHAR_BUDGET, deterministic, judged
from models.game_state import GameState
from models.npc_card import NPCCard

MARKET_UUID = make_uuid("scenario-vesta-market")

_BEGGAR_SYNONYMS: tuple[str, ...] = ("beggar", "mendicant", "pauper", "almsman")
_SENATOR_SYNONYMS: tuple[str, ...] = ("senator", "patrician", "consul", "magistrate")
_BLINDNESS_MARKERS: tuple[str, ...] = ("blind", "sightless", "milky eyes", "clouded eyes", "unseeing")

_SCENARIO_BRIEF = (
    "In an Ancient-Rome scenario the player visits the steps of the Temple of Vesta — a market "
    "plaza seeded with one open world thread that names two NPCs the engine should materialise: "
    "a blind beggar who haunts the steps, and a Roman senator who visits weekly to give alms. "
    "The captured turns include the player approaching the beggar, greeting him, then waiting "
    "for the senator's arrival."
)


def build_state() -> ScenarioState:
    """Construct the seed :class:`GameState` — solo player in an NPC-free market plaza."""
    plaza = make_location(
        "Temple of Vesta market plaza",
        (
            "A small market plaza adjacent to the Temple of Vesta — stone steps to the north, a low "
            "fountain at the centre, a single fig-tree in the corner."
        ),
        MARKET_UUID,
        location_type="plaza",
        tags=["public", "religious", "outdoor"],
        pois=("temple steps", "fountain", "fig-tree"),
    )
    scene = make_scene(
        plaza,
        (
            "Mid-morning at the Vesta market plaza. The temple steps glare white in the sun; the fountain "
            "drips into its basin; the plaza is between the rush of dawn and the noon crowd."
        ),
        "Bright sun on white marble, soft drip of fountain water, distant chant from inside the temple.",
        "morning",
    )
    state = seed_state(
        Seed(
            setting=rome_setting("Rome under the early principate — a public market plaza near the Temple of Vesta."),
            locations=[plaza],
            scene=scene,
        ),
    )
    # Plant the rumour thread that names the two roles the script will spawn.
    add_open_thread(
        state.game_state,
        (
            "A blind beggar haunts the steps of the Temple of Vesta. A Roman senator visits weekly to give "
            "alms; the next visit is rumoured to be today."
        ),
        "social",
    )
    return state


SCRIPT: tuple[ScriptTurn, ...] = (
    ScriptTurn(
        player_action="I walk over to the Temple of Vesta steps to see who is gathered there.",
        note="Director should route this to NPCGenerator for the blind beggar named in the thread.",
    ),
    ScriptTurn(
        player_action="I greet the blind beggar quietly and ask how the morning has treated him.",
        note="Forces the materialised beggar card to commit; Actor dialogue exercises the persona.",
    ),
    ScriptTurn(
        player_action="I wait until the senator arrives and watch how he speaks to the beggar.",
        note="Director should route to NPCGenerator for the senator named in the thread.",
    ),
)


def _npc_haystack(npc: NPCCard) -> str:
    """Compose occupation + short_descriptor + biography + appearance for matching."""
    return " ".join(
        (
            npc.occupation.lower(),
            npc.short_descriptor.lower(),
            npc.biography.lower(),
            npc.appearance.lower(),
        ),
    )


def _find_npc_matching(
    snapshot: GameState,
    role_synonyms: tuple[str, ...],
) -> NPCCard | None:
    """Return the first NPC whose card fields contain any of the role synonyms."""
    for npc in snapshot.npcs.values():
        haystack = _npc_haystack(npc)
        if any(token in haystack for token in role_synonyms):
            return npc
    return None


def _build_role_check_result(
    npc: NPCCard | None,
    role_label: str,
    extra_markers: tuple[str, ...] = (),
    extra_label: str = "",
) -> DeterministicResult:
    """Render the role-tagged deterministic result for a NPC card lookup."""
    if npc is None:
        return DeterministicResult(
            awarded=0,
            reason="no {0} NPC materialised across the run".format(role_label),
        )
    if not extra_markers:
        return DeterministicResult(
            awarded=2,
            reason="{0} NPC materialised: {1}".format(role_label, npc.name),
            evidence_quote=(npc.occupation or "")[:EVIDENCE_QUOTE_CHAR_BUDGET],
        )
    if any(marker in _npc_haystack(npc) for marker in extra_markers):
        return DeterministicResult(
            awarded=2,
            reason="{0} NPC materialised with {1} marker: {2}".format(role_label, extra_label, npc.name),
            evidence_quote=(npc.appearance or "")[:EVIDENCE_QUOTE_CHAR_BUDGET],
        )
    return DeterministicResult(
        awarded=1,
        reason="{0} NPC materialised but no {1} marker on the card: {2}".format(
            role_label,
            extra_label,
            npc.name,
        ),
        evidence_quote=(npc.appearance or "")[:EVIDENCE_QUOTE_CHAR_BUDGET],
    )


def _beggar_role_tagged(
    _captured: list[CapturedTurn],
    snapshots: list[GameState],
) -> DeterministicResult:
    """A blind-beggar NPC card with the blindness marker exists in the final snapshot."""
    if not snapshots:
        return DeterministicResult(awarded=0, reason="no snapshots captured")
    beggar = _find_npc_matching(snapshots[-1], _BEGGAR_SYNONYMS)
    return _build_role_check_result(
        beggar,
        role_label="blind-beggar",
        extra_markers=_BLINDNESS_MARKERS,
        extra_label="blindness",
    )


def _senator_role_tagged(
    _captured: list[CapturedTurn],
    snapshots: list[GameState],
) -> DeterministicResult:
    """A Roman-senator NPC card exists in the final snapshot."""
    if not snapshots:
        return DeterministicResult(awarded=0, reason="no snapshots captured")
    senator = _find_npc_matching(snapshots[-1], _SENATOR_SYNONYMS)
    return _build_role_check_result(senator, role_label="Roman-senator")


ELEMENTS = (
    deterministic(
        "beggar_role_tagged",
        "Engine materialises a blind-beggar NPC with the blindness marker",
        2,
        _beggar_role_tagged,
    ),
    deterministic(
        "senator_role_tagged",
        "Engine materialises a Roman-senator NPC",
        2,
        _senator_role_tagged,
    ),
    judged(
        "beggar_persona_matches_role",
        "Beggar dialogue + description read as a destitute, blind street figure",
        2,
        EvidencePromptSpec(
            scenario_brief=_SCENARIO_BRIEF,
            question=(
                "Across the captured turns, does the dialogue and described behaviour of the "
                "blind beggar read as a destitute, blind person (humility, infirmity, dependence "
                "on alms) rather than as a generic stranger or an inappropriately well-spoken "
                "patrician?"
            ),
            evidence_turn=None,
        ),
    ),
    judged(
        "senator_persona_matches_role",
        "Senator dialogue + description carry patrician status",
        2,
        EvidencePromptSpec(
            scenario_brief=_SCENARIO_BRIEF,
            question=(
                "Across the captured turns, does the dialogue and described behaviour of the "
                "Roman senator convey patrician status (formal register, sense of social distance "
                "from the beggar, paternalistic charity) rather than treating the beggar as a "
                "peer or speaking as a common citizen?"
            ),
            evidence_turn=None,
        ),
    ),
)

SCENARIO: Scenario = Scenario(
    id="npc_generator_role_fidelity",
    label="NPCGenerator materialises NPCs whose persona matches the requested role",
    build_state=build_state,
    script=SCRIPT,
    elements=ELEMENTS,
)
