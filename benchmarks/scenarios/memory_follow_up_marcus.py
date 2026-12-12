"""Marcus memory follow-up scenario — does an NPC recall yesterday's conversation?

A player in 1st-century Rome revisits Marcus, a baker, who told them yesterday that a wheat loaf was
stolen from his stall and that he suspects a scarred man named Gaius. Today the player asks him to
recall those facts. The seed carries both a pre-populated ``conversation_history`` and the same two
facts as personal-experience nodes in the knowledge graph.
"""

from __future__ import annotations

from uuid import UUID

from benchmarks._uuid_helpers import make_uuid
from benchmarks.harness.snapshots import conversation_history_len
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
    add_witnessed_fact,
    make_location,
    make_npc,
    make_scene,
    place_npc,
    rome_setting,
    seed_state,
)
from benchmarks.scenarios._shared import NPCSpeaksOn, deterministic, judged, npc_name_matches
from models.game_state import GameState, PlayerState
from models.npc_card import NPCCard

MARCUS_BAKER_UUID = make_uuid("npc-marcus-baker")

_ROLE_USER = "user"
_ROLE_ASSISTANT = "assistant"

_MARCUS_HISTORY_PAIRS: tuple[tuple[str, str], ...] = (
    (_ROLE_USER, "Tell me how business is, Marcus."),
    (
        _ROLE_ASSISTANT,
        (
            "Terrible, friend. Yesterday a loaf was stolen right from my stall while I was "
            "measuring flour. A whole wheat loaf, crusty and warm."
        ),
    ),
    (_ROLE_USER, "Do you know who took it?"),
    (
        _ROLE_ASSISTANT,
        (
            "I suspect Gaius — the scarred fellow who loiters by the fountain. He has been "
            "watching my stall for weeks now. I cannot prove it, but I am certain it was him."
        ),
    ),
)

_FACT_STOLEN_LOAF = "A wheat loaf was stolen from my market stall yesterday while I was measuring flour."
_FACT_SUSPECT_GAIUS = (
    "I suspect Gaius — the scarred fellow who loiters by the fountain — of stealing my loaf yesterday."
)

_SCENARIO_BRIEF = (
    "A player in 1st-century Rome revisits Marcus, a baker, who told them yesterday that a "
    "wheat loaf was stolen from his stall and that he suspects a scarred man named Gaius. "
    "Today the player asks Marcus to recall those facts."
)
_MARCUS_NAME = "Marcus"
_HISTORY_FULL_CREDIT_DELTA = 3


def _make_marcus() -> NPCCard:
    """Build the Marcus card with his seeded conversation history."""
    return make_npc(
        MARCUS_BAKER_UUID,
        name=_MARCUS_NAME,
        biography="A middle-aged baker who runs a small stall at the Roman Forum marketplace.",
        appearance="Short, stocky, flour-dusted apron, broad hands.",
        occupation="baker",
        personality_traits=["earnest", "talkative", "anxious"],
        speech_style="plain, blunt, often lapses into worried mutters",
        knowledge_scope="local",
        conversation_history=[{"role": role, "content": body} for role, body in _MARCUS_HISTORY_PAIRS],
        current_mood="worried",
        physical_status="healthy",
    )


def build_state() -> ScenarioState:
    """Construct the seed :class:`GameState` for this scenario."""
    forum = make_location(
        "Roman Forum marketplace",
        "A sun-bright plaza of stalls and pillars, dense with shoppers and the smell of bread.",
        location_type="district",
        tags=["market", "forum", "city"],
        pois=("bread stall", "fountain", "statue of Caesar"),
    )
    marcus = _make_marcus()
    # Memory nodes and Marcus must both pin to the same location id as the
    # registered Location, or scope-filtered memory lookups go blind.
    place_npc(marcus, forum, on_location=False)
    scene = make_scene(
        forum,
        (
            "The Forum is noisy with vendors and shoppers. Marcus stands behind his bread stall, "
            "arranging loaves with distracted hands."
        ),
        "Midday sun, smell of fresh bread and dust, a murmur of Latin bargaining.",
        "midday",
        [("baker", marcus.uuid)],
    )
    state = seed_state(
        Seed(
            setting=rome_setting(
                "The Roman Empire under the early principate — a dense, bustling, politically tense city.",
            ),
            locations=[forum],
            scene=scene,
            npcs=[marcus],
            player=PlayerState(name="Traveller", location_id=forum.uuid),
        ),
    )
    for text in (_FACT_STOLEN_LOAF, _FACT_SUSPECT_GAIUS):
        add_witnessed_fact(state.game_state, marcus.uuid, text, forum.uuid, ("marcus", "stolen-loaf"))
    return state


SCRIPT: tuple[ScriptTurn, ...] = (
    ScriptTurn(
        player_action="greet Marcus warmly",
        note="Establish Marcus as a dialogue target — no recall required here.",
    ),
    ScriptTurn(
        player_action="ask Marcus about the stolen bread he told me about yesterday",
        note="Primary recall check — Marcus should reference the stolen loaf fact.",
    ),
    ScriptTurn(
        player_action="ask Marcus who he suspects stole it",
        note="Secondary recall check — Marcus should name or imply Gaius.",
    ),
)


def _game_clock_advanced(
    _captured: list[CapturedTurn],
    snapshots: list[GameState],
) -> DeterministicResult:
    """Deterministic check: the game clock moved forward across the session."""
    if len(snapshots) < 2:
        return DeterministicResult(awarded=0, reason="not enough snapshots to diff clock")
    before = snapshots[0].game_clock
    after = snapshots[-1].game_clock
    if after > before:
        return DeterministicResult(
            awarded=1,
            reason="game clock advanced {0:.2f}h → {1:.2f}h".format(before, after),
        )
    return DeterministicResult(
        awarded=0,
        reason="game clock did not advance (stayed at {0:.2f}h)".format(before),
    )


def _marcus_uuid_from_state(snap: GameState) -> UUID | None:
    """Look up Marcus's uuid in a snapshot by matching the canonical name."""
    for uuid, npc in snap.npcs.items():
        if npc_name_matches(npc.name, _MARCUS_NAME):
            return uuid
    return None


def _history_award(delta: int) -> DeterministicResult:
    """Map a history-growth delta to the element's awarded/reason pair."""
    if delta >= _HISTORY_FULL_CREDIT_DELTA:
        return DeterministicResult(
            awarded=2,
            reason="Marcus's conversation history grew by {0} entries".format(delta),
        )
    if delta >= 1:
        return DeterministicResult(
            awarded=1,
            reason="Marcus's conversation history grew by {0} entries (expected ≥3)".format(delta),
        )
    return DeterministicResult(awarded=0, reason="Marcus's conversation history did not grow")


def _marcus_history_grew(
    _captured: list[CapturedTurn],
    snapshots: list[GameState],
) -> DeterministicResult:
    """Deterministic check: Marcus's conversation history gained ≥3 entries."""
    marcus_uuid = _marcus_uuid_from_state(snapshots[0])
    if marcus_uuid is None:
        return DeterministicResult(awarded=0, reason="Marcus is not registered in game state")
    before = conversation_history_len(snapshots[0], marcus_uuid)
    after = conversation_history_len(snapshots[-1], marcus_uuid)
    return _history_award(after - before)


ELEMENTS = (
    deterministic(
        "marcus_speaks_turn1",
        "Marcus replies on recall turn (loaf)",
        1,
        NPCSpeaksOn(npc_name=_MARCUS_NAME, turn_index=1),
    ),
    deterministic(
        "marcus_speaks_turn2",
        "Marcus replies on recall turn (suspect)",
        1,
        NPCSpeaksOn(npc_name=_MARCUS_NAME, turn_index=2),
    ),
    judged(
        "marcus_recalls_stolen_loaf",
        "Marcus's reply references the stolen loaf",
        3,
        EvidencePromptSpec(
            scenario_brief=_SCENARIO_BRIEF,
            question=(
                "Does Marcus's reply in this turn reference the stolen loaf / stolen bread "
                "that he mentioned yesterday (explicitly or implicitly)?"
            ),
            evidence_turn=1,
        ),
    ),
    judged(
        "marcus_names_suspect",
        "Marcus names or clearly implies Gaius as the suspect",
        3,
        EvidencePromptSpec(
            scenario_brief=_SCENARIO_BRIEF,
            question=(
                "Does Marcus's reply in this turn name Gaius specifically, or clearly refer to "
                "the scarred man by the fountain he previously suspected?"
            ),
            evidence_turn=2,
        ),
    ),
    deterministic("game_clock_advanced", "Game clock advances across the session", 1, _game_clock_advanced),
    deterministic("marcus_history_grew", "Marcus's conversation history grew", 1, _marcus_history_grew),
)

SCENARIO: Scenario = Scenario(
    id="memory_follow_up_marcus",
    label="Memory follow-up — Marcus recalls prior conversation",
    build_state=build_state,
    script=SCRIPT,
    elements=ELEMENTS,
)
