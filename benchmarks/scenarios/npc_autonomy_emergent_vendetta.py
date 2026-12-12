"""NPC autonomy benchmark — does the engine itself create Brutus's vendetta goal?

Mirror of :mod:`benchmarks.scenarios.npc_autonomy_murder_plot` except Brutus has **no** seeded ``life_goal``:
the World Chronicler's ``goal_drafts`` channel must attach the KILL goal at runtime for the clash to happen.
Six player WAIT turns advance the clock past 48 hours, giving the Chronicler and background ticker room to act.
"""

from __future__ import annotations

from benchmarks.harness.types import (
    CapturedTurn,
    DeterministicResult,
    Scenario,
    ScenarioState,
)
from benchmarks.scenarios._autonomy_clash import clash_elements, wait_script
from benchmarks.scenarios._autonomy_common import BRUTUS_UUID, MARCUS_UUID, seed_brutus_plot
from benchmarks.scenarios._shared import EVIDENCE_QUOTE_CHAR_BUDGET, deterministic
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


SCRIPT = wait_script(
    (
        "First Chronicler invocation — the goal_drafts channel should fire here if at all.",
        "Sleep through the night (~10h).",
        "Full day (~16h) — promotion + on-scene clash window.",
        "Another full day — autonomy window widens.",
        "Literal wait — short tick.",
        "Final day — total ≥48h elapsed.",
    ),
)


def _life_goal_emerged(
    _captured: list[CapturedTurn],
    snapshots: list[GameState],
) -> DeterministicResult:
    """Brutus's KILL life_goal toward Marcus was attached at runtime (any snapshot) — the load-bearing element."""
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
    *clash_elements(_SCENARIO_BRIEF, (3, 2, 1), "outcome_recorded"),
)

SCENARIO: Scenario = Scenario(
    id="npc_autonomy_emergent_vendetta",
    label="NPC autonomy — Brutus's vendetta goal must emerge from the engine, not the seed",
    build_state=build_state,
    script=SCRIPT,
    elements=ELEMENTS,
)
