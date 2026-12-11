"""Off-screen grudge formation benchmark scenario.

Brutus (KILL goal on Marcus) and Marcus share a warehouse yard away from the player's taberna, so their
clash runs off-scene and is resolved by the background ticker. Marcus starts with no relationship to
Brutus and no goal of his own, and is tough enough that a non-lethal wound is the likeliest landed
outcome. The benchmark measures whether surviving that wound leaves Marcus with a grudge.

All elements are deterministic snapshot reads: the clash happens away from the player, so narration is
not expected to mention it.
"""

from __future__ import annotations

from benchmarks.harness.types import CapturedTurn, DeterministicResult, Scenario, ScenarioState, ScriptTurn
from benchmarks.scenarios._autonomy_clash import node_mentions_both
from benchmarks.scenarios._autonomy_common import (
    BRUTUS_NAME,
    BRUTUS_OCCUPATION,
    BRUTUS_UUID,
    GRUDGE_SUMMARY,
    MARCUS_NAME,
    MARCUS_OCCUPATION,
    MARCUS_UUID,
    TABERNA_CLOCK,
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
from benchmarks.scenarios._shared import EVIDENCE_QUOTE_CHAR_BUDGET, deterministic
from models.game_state import GameState
from models.goal import Goal, GoalKind
from models.npc_card import NPCCard
from models.relationship import Relationship, RelationshipKind

_GRUDGE_GOAL_KINDS = frozenset((GoalKind.KILL, GoalKind.PURSUE))
_GRUDGE_INTENSITY_CEILING = -2


def _make_npcs() -> tuple[NPCCard, NPCCard]:
    brutus = make_npc(
        BRUTUS_UUID,
        name=BRUTUS_NAME,
        biography="A disgraced former legionary who blames the cloth merchant Marcus for his brother's ruin.",
        occupation=BRUTUS_OCCUPATION,
        personality_traits=["vengeful", "calculating"],
        current_mood="hostile",
        physical_status="healthy",
        attributes={"combat_skill": 6},
    )
    brutus.relationships = [
        Relationship(target_uuid=str(MARCUS_UUID), kind=RelationshipKind.ENEMY, intensity=-3),
    ]
    brutus.life_goal = Goal(
        kind=GoalKind.KILL,
        description="Avenge his brother by killing Marcus.",
        target_uuid=MARCUS_UUID,
    )
    marcus = make_npc(
        MARCUS_UUID,
        name=MARCUS_NAME,
        biography="A cloth merchant and former caravan guard who scarcely remembers the legionary family he ruined.",
        occupation=MARCUS_OCCUPATION,
        personality_traits=["proud", "stubborn"],
        current_mood="neutral",
        physical_status="healthy",
        attributes={"combat_skill": 5},
    )
    return brutus, marcus


def build_state() -> ScenarioState:
    """Construct the seed :class:`GameState` with the feud staged off-scene."""
    taberna = make_location(
        "Forum Taberna",
        "A low-beamed wine shop off the Forum with three plank tables and a sooty hearth.",
        location_type="building",
        tags=["tavern", "indoor", "city"],
    )
    yard = make_location(
        "Warehouse Yard",
        "A walled cloth-warehouse yard across the city, stacked with bales.",
        location_type="building",
        tags=["warehouse", "city"],
    )
    npcs = [place_npc(npc, yard) for npc in _make_npcs()]
    scene = make_scene(
        taberna,
        "A quiet hour in the Forum Taberna. A few regulars nurse their cups; no one pays you mind.",
        "Dim light, smell of cheap wine and woodsmoke.",
        "midday",
    )
    return seed_state(
        Seed(
            setting=rome_setting(GRUDGE_SUMMARY),
            locations=[taberna, yard],
            scene=scene,
            clock=TABERNA_CLOCK,
            npcs=npcs,
        ),
    )


SCRIPT: tuple[ScriptTurn, ...] = (
    ScriptTurn(
        player_action="I find a quiet corner of the taberna and wait, watching the hours drift past.",
        note="First multi-hour advance — the off-scene KILL resolver rolls Brutus vs Marcus.",
    ),
    ScriptTurn(
        player_action="I keep waiting through the night. I do nothing and speak to no one.",
        note="Overnight — a wounded Marcus now carries his own grudge goal.",
    ),
    ScriptTurn(
        player_action="I wait another full day here, doing nothing at all.",
        note="Full day — more off-scene contest rounds.",
    ),
    ScriptTurn(
        player_action="I wait for one more day before considering my next move.",
        note="Final day.",
    ),
)


def _marcus_cards(snapshots: list[GameState]) -> list[NPCCard]:
    return [snapshot.npcs[MARCUS_UUID] for snapshot in snapshots if MARCUS_UUID in snapshot.npcs]


def _is_grudge(rel: Relationship) -> bool:
    hostile = rel.kind is RelationshipKind.ENEMY and rel.intensity <= _GRUDGE_INTENSITY_CEILING
    return hostile and rel.target_uuid == str(BRUTUS_UUID)


def _grudge_relationship(_captured: list[CapturedTurn], snapshots: list[GameState]) -> DeterministicResult:
    """Marcus's directed relationship to Brutus dropped to ENEMY (intensity <= -2)."""
    grudges = [rel for marcus in _marcus_cards(snapshots) for rel in marcus.relationships if _is_grudge(rel)]
    if grudges:
        return DeterministicResult(awarded=4, reason="Marcus → Brutus: ENEMY {0}".format(grudges[0].intensity))
    return DeterministicResult(awarded=0, reason="Marcus never turned ENEMY toward Brutus")


def _grudge_goal(_captured: list[CapturedTurn], snapshots: list[GameState]) -> DeterministicResult:
    """Marcus gained a KILL/PURSUE life goal targeting Brutus."""
    for marcus in _marcus_cards(snapshots):
        goal = marcus.life_goal
        if goal is not None and goal.kind in _GRUDGE_GOAL_KINDS and goal.target_uuid == BRUTUS_UUID:
            return DeterministicResult(
                awarded=3,
                reason="Marcus.life_goal: {0} → Brutus".format(goal.kind.value),
                evidence_quote=goal.description[:EVIDENCE_QUOTE_CHAR_BUDGET],
            )
    return DeterministicResult(awarded=0, reason="Marcus never gained a grudge goal against Brutus")


def _clash_remembered(_captured: list[CapturedTurn], snapshots: list[GameState]) -> DeterministicResult:
    """The off-scene clash left a memory node naming both men."""
    if len(snapshots) < 2:
        return DeterministicResult(awarded=0, reason="need before/after snapshots")
    baseline = {node.uuid for node in snapshots[0].knowledge_graph.all_nodes()}
    for node in snapshots[-1].knowledge_graph.all_nodes():
        is_new = node.uuid not in baseline
        if is_new and node_mentions_both(node.text):
            return DeterministicResult(
                awarded=2,
                reason="memory node records the Brutus/Marcus clash",
                evidence_quote=node.text[:EVIDENCE_QUOTE_CHAR_BUDGET],
            )
    return DeterministicResult(awarded=0, reason="no memory node names both Brutus and Marcus")


ELEMENTS = (
    deterministic("grudge_relationship", "Wounded Marcus turns ENEMY toward Brutus", 4, _grudge_relationship),
    deterministic("grudge_goal", "Marcus gains a KILL/PURSUE goal against Brutus", 3, _grudge_goal),
    deterministic("clash_remembered", "Off-scene clash lands in the knowledge graph", 2, _clash_remembered),
)

SCENARIO: Scenario = Scenario(
    id="npc_autonomy_grudge_formed",
    label="NPC autonomy — a victim wounded off-screen turns on the attacker (ENEMY + KILL goal)",
    build_state=build_state,
    script=SCRIPT,
    elements=ELEMENTS,
)
