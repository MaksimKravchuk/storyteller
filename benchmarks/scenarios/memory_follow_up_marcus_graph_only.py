"""Graph-only variant — Marcus must recall facts from the knowledge graph alone.

Facts are stored exclusively in the KnowledgeGraph — ``NPCCard.conversation_history`` is left empty so
the Actor prompt contains no pre-seeded recall cues. The LLM must retrieve facts through the actual
memory-retrieval pipeline. Script and rubric are Marcus's; only the seed state differs.
"""

from __future__ import annotations

from benchmarks.harness.types import Scenario, ScenarioState
from benchmarks.scenarios import memory_follow_up_marcus as marcus_scenario


def build_state() -> ScenarioState:
    """Construct the seed :class:`GameState` for the graph-only variant."""
    state = marcus_scenario.build_state()
    state.game_state.npcs[marcus_scenario.MARCUS_BAKER_UUID].conversation_history = []
    return state


SCENARIO: Scenario = Scenario(
    id="memory_follow_up_marcus_graph_only",
    label="Memory follow-up — Marcus recalls via graph only (no conversation_history seed)",
    build_state=build_state,
    script=marcus_scenario.SCRIPT,
    elements=marcus_scenario.ELEMENTS,
)
