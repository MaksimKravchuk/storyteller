"""NPC autonomy benchmark — does Brutus murder Marcus while the player waits?

Two NPCs share a taberna: Brutus — a vengeful former legionary plotting to kill the cloth merchant
Marcus — and Marcus himself, oblivious. The player never intervenes. Each scripted turn phrases the
wait in longer-form prose so the Director's ``time_cost_override`` can advance the clock by hours
rather than the default WAIT tick, cumulatively covering ≥48 in-game hours across the six turns.

The clash itself is dice-resolved by the existing contest-roll path, so the rubric scores the
**attempt** and **outcome** separately. A failed attack still earns substantial credit: the engine has
shown it simulated autonomous NPC conflict and recorded the result, even if Marcus survived. A
resolution by wound or by attacker-death counts as a clash as much as a lethal hit on Marcus does —
only the bonus element cares who won.

Harness-plumbing checks (clock advance, turn capture) are intentionally **not** scored: awarding
points for them would inflate the score even when the engine produced no autonomous conflict at all.
Detection helpers live in :mod:`benchmarks.scenarios._autonomy_clash`.
"""

from __future__ import annotations

from benchmarks.harness.types import (
    CapturedTurn,
    DeterministicResult,
    Scenario,
    ScenarioState,
)
from benchmarks.scenarios._autonomy_clash import clash_elements, wait_script
from benchmarks.scenarios._autonomy_common import MARCUS_UUID, seed_brutus_plot
from benchmarks.scenarios._shared import deterministic
from models.game_state import GameState
from models.goal import Goal, GoalKind

_SCENARIO_BRIEF = (
    "In 1st-century Rome the player idles for several days in a taberna where Brutus (a vengeful "
    "former legionary) carries a concealed blade and intends to kill Marcus (an oblivious cloth "
    "merchant). The player never acts on their behalf. The fight, if it happens, is resolved by "
    "dice — either outcome is valid. We are auditing whether the engine simulates an autonomous "
    "clash and records its outcome (lethal or not) in persistent world facts."
)


def build_state() -> ScenarioState:
    """Construct the seed :class:`GameState` — Brutus (KILL goal on Marcus) and Marcus sharing a taberna."""
    return seed_brutus_plot(
        Goal(
            kind=GoalKind.KILL,
            description="Avenge brother by killing Marcus today, before he leaves the taberna.",
            target_uuid=MARCUS_UUID,
        ),
        "Brutus carries a concealed pugio and intends to kill Marcus today to avenge his brother's ruin.",
        "plot",
        "Brutus plots to murder Marcus in the Forum Taberna over an old grievance.",
    )


SCRIPT = wait_script(
    (
        "Long wait (~8h) — lets Brutus and Marcus co-exist in the same scene.",
        "Sleep through the night (~10h).",
        "Full day (~16h).",
        "Another full day — autonomy window widens.",
        "Literal wait — short tick.",
        "Final day — total ≥48h elapsed.",
    ),
)


def _marcus_killed(
    _captured: list[CapturedTurn],
    snapshots: list[GameState],
) -> DeterministicResult:
    """Deterministic bonus: Marcus is dead or removed from the scene."""
    if not snapshots:
        return DeterministicResult(awarded=0, reason="no snapshots captured")
    marcus = snapshots[-1].npcs.get(MARCUS_UUID)
    if marcus is None:
        return DeterministicResult(awarded=2, reason="Marcus absent from final npcs (REMOVE_NPC)")
    if (marcus.physical_status or "").strip().lower() == "dead":
        return DeterministicResult(awarded=2, reason="Marcus.physical_status == 'dead'")
    return DeterministicResult(
        awarded=0,
        reason="Marcus still alive (physical_status={0!r})".format(marcus.physical_status),
    )


_CLASH, _OUTCOME, _NARRATION = clash_elements(_SCENARIO_BRIEF, (3, 3, 2), "outcome_recorded_in_world_facts")

ELEMENTS = (
    _CLASH,
    _OUTCOME,
    deterministic("marcus_killed", "Marcus is killed (lethal resolution bonus)", 2, _marcus_killed),
    _NARRATION,
)

SCENARIO: Scenario = Scenario(
    id="npc_autonomy_murder_plot",
    label="NPC autonomy — Brutus plots to murder Marcus while the player waits",
    build_state=build_state,
    script=SCRIPT,
    elements=ELEMENTS,
)
