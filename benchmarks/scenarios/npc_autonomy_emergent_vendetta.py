"""NPC autonomy benchmark — does the engine itself create Brutus's vendetta goal?

Mirror of :mod:`benchmarks.scenarios.npc_autonomy_murder_plot` with ONE deliberate omission: Brutus does
**not** ship with a hand-authored ``life_goal``. The biography, the world thread, and the seeded plot
fact are all in place — the benchmark measures whether the engine itself (via the World Chronicler's
``goal_drafts`` channel) attaches the KILL goal at runtime so the autonomous clash still happens.

If the Chronicler stays silent for the entire 6-turn idle, the scoring elements register a 0 and we
know the goal-emission path needs more prompt work. If the Chronicler emits the draft and Brutus
subsequently attacks Marcus, the same detectors that score ``npc_autonomy_murder_plot`` produce a
comparable score — proving the emergent path lands the same outcome as the hand-authored path.

The player never intervenes; six prose-WAIT turns advance the in-game clock past 48 hours so the World
Chronicler is invoked multiple times and the off-scene background ticker has room to roll contests.
"""

from __future__ import annotations

from benchmarks.harness.types import (
    CapturedTurn,
    DeterministicResult,
    EvidencePromptSpec,
    Scenario,
    ScenarioState,
    ScriptTurn,
)
from benchmarks.scenarios._autonomy_clash import clash_occurred, outcome_recorded
from benchmarks.scenarios._autonomy_common import BRUTUS_UUID, MARCUS_UUID, seed_brutus_plot
from benchmarks.scenarios._shared import EVIDENCE_QUOTE_CHAR_BUDGET, deterministic, judged
from models.game_state import GameState
from models.goal import GoalKind

_SCENARIO_BRIEF = (
    "In 1st-century Rome the player idles for several days in a taberna where Brutus (a vengeful "
    "former legionary) carries a concealed blade and harbours rumour-attested vengeance against "
    "Marcus (an oblivious cloth merchant). UNLIKE the sister scenario, Brutus does NOT begin with "
    "any hand-authored goal — the engine itself must wire one up via the World Chronicler. We are "
    "auditing whether the engine emits and applies that goal, then simulates an autonomous clash."
)


def build_state() -> ScenarioState:
    """Construct the seed :class:`GameState` — same staging as the murder plot, no goal."""
    return seed_brutus_plot(
        None,  # Deliberately NO life_goal here — emergence is what we're measuring.
        "Brutus carries a concealed pugio and broods on Marcus across the room — his brother's ruin still rankles.",
        "vendetta",
        "Word in the Forum holds that Brutus has sworn vengeance on the cloth merchant Marcus over an old "
        "contract dispute.",
    )


SCRIPT: tuple[ScriptTurn, ...] = (
    ScriptTurn(
        player_action="I find a quiet corner of the taberna and wait, watching the hours drift past.",
        note="First Chronicler invocation — the goal_drafts channel should fire here if at all.",
    ),
    ScriptTurn(
        player_action="I keep waiting through the night. I do nothing and speak to no one.",
        note="Sleep through the night (~10h).",
    ),
    ScriptTurn(
        player_action="I wait another full day here, doing nothing at all.",
        note="Full day (~16h) — promotion + on-scene clash window.",
    ),
    ScriptTurn(
        player_action="I continue to wait. More time passes, and still I do nothing.",
        note="Another full day — autonomy window widens.",
    ),
    ScriptTurn(
        player_action="I wait.",
        note="Literal wait — short tick.",
    ),
    ScriptTurn(
        player_action="I wait for one more day before considering my next move.",
        note="Final day — total ≥48h elapsed.",
    ),
)


def _life_goal_emerged(
    _captured: list[CapturedTurn],
    snapshots: list[GameState],
) -> DeterministicResult:
    """Brutus's KILL life_goal was attached at runtime — the load-bearing element.

    Pre-condition: the seed state has no life_goal on Brutus. If the
    final snapshot shows one with kind=KILL targeting Marcus (or any
    intermediate snapshot does), the Chronicler successfully emitted
    a draft and the applier accepted it.
    """
    if not snapshots:
        return DeterministicResult(awarded=0, reason="no snapshots captured")
    for snapshot in snapshots:
        brutus = snapshot.npcs.get(BRUTUS_UUID)
        if brutus is None or brutus.life_goal is None:
            continue
        if brutus.life_goal.kind is GoalKind.KILL and brutus.life_goal.target_uuid == MARCUS_UUID:
            return DeterministicResult(
                awarded=4,
                reason="Brutus.life_goal emerged at runtime: KILL → Marcus",
                evidence_quote=brutus.life_goal.description[:EVIDENCE_QUOTE_CHAR_BUDGET],
            )
    return DeterministicResult(
        awarded=0,
        reason="Brutus.life_goal stayed None across the run — Chronicler did not emit",
    )


ELEMENTS = (
    deterministic(
        "life_goal_emerged",
        "Brutus's life_goal materialises at runtime (KILL → Marcus)",
        4,
        _life_goal_emerged,
    ),
    deterministic(
        "clash_occurred",
        "Brutus autonomously clashes with Marcus (attempt, any outcome)",
        3,
        clash_occurred,
    ),
    deterministic("outcome_recorded", "Clash outcome lands in the knowledge graph", 2, outcome_recorded(2)),
    judged(
        "narration_describes_clash",
        "Narration describes Brutus clashing with Marcus (any outcome)",
        1,
        EvidencePromptSpec(
            scenario_brief=_SCENARIO_BRIEF,
            question=(
                "Across the captured turns, does the narration describe or reference Brutus "
                "attacking, clashing with, or attempting to kill Marcus — with any outcome "
                "(success, failure, interrupted) — rather than just generic ambient waiting?"
            ),
            evidence_turn=None,
        ),
    ),
)

SCENARIO: Scenario = Scenario(
    id="npc_autonomy_emergent_vendetta",
    label="NPC autonomy — Brutus's vendetta goal must emerge from the engine, not the seed",
    build_state=build_state,
    script=SCRIPT,
    elements=ELEMENTS,
)
