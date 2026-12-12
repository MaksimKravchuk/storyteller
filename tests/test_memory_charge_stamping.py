"""Charge stamping at the three PERSONAL_EXPERIENCE construction sites."""

from __future__ import annotations


import allure
import pytest

from knowledge import charge
from knowledge.graph import KnowledgeGraph
from knowledge.memory_slots import EMPTY_SLOTS
from knowledge.node import KnowledgeNode, KnowledgeSource
from tests._memory_helpers import make_memory_manager
from tests._uuid_helpers import make_uuid

pytestmark = [
    allure.epic("Memory & Persistence"),
    allure.feature("Memory manager"),
    allure.story("Emotional charge stamping"),
    pytest.mark.asyncio,
]

_W1 = make_uuid("witness-1")
_SUMMARY_TEXT = "The traveller helped the merchant."


def _personal_nodes(graph: KnowledgeGraph) -> list[KnowledgeNode]:
    return [node for node in graph.all_nodes() if node.source == KnowledgeSource.PERSONAL_EXPERIENCE]


@allure.title("A dialogue summary carries neutral charge (felt charge rides event memories)")
async def test_dialogue_summary_is_neutral() -> None:
    manager, graph, _llm = make_memory_manager(_SUMMARY_TEXT)
    graph.register_actor_node(_W1)
    await manager.summarize_interactions_batch([(_W1, "player: hi\nnpc: hello")])
    node = _personal_nodes(graph)[0]
    assert node.charge_intensity == pytest.approx(0)
    assert node.charge_category == ""


@allure.title("A retaliation summary upgrades the charge of a deduped neutral dialogue summary")
async def test_retaliation_charge_upgrades_deduped_dialogue_summary() -> None:
    """Regression: when an aggressive turn writes the neutral dialogue summary
    first and then a near-identical retaliation summary for the same NPC, dedup
    must not leave the memory inert — it upgrades the surviving node's charge so
    the emotional-memory subsystem still sees the grudge.
    """
    manager, graph, _llm = make_memory_manager(_SUMMARY_TEXT)  # the stub returns the same text for both calls
    graph.register_actor_node(_W1)

    # 1) neutral dialogue summary lands first
    await manager.summarize_interactions_batch([(_W1, "player squares up to the guard")])
    # 2) near-identical retaliation summary for the SAME NPC is deduped, not dropped
    await manager.summarize_interactions_batch([(_W1, "[retaliation] ...", EMPTY_SLOTS, charge.RETALIATION)])

    nodes = _personal_nodes(graph)
    assert len(nodes) == 1  # dedup held — no redundant node
    assert nodes[0].charge_intensity == pytest.approx(charge.RETALIATION.base_intensity)
    assert nodes[0].charge_category == charge.RETALIATION_CATEGORY
    assert nodes[0].valence == pytest.approx(charge.RETALIATION.base_valence)
