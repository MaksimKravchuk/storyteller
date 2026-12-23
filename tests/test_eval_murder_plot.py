"""Offline checks for the KILL goal counterfactual."""

import allure

from cast.npc import goals, opportunity
from evals import test_autonomy_murder_plot as plot


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("Benchmark harness")
@allure.story("Autonomous attack")
@allure.title("Only the KILL goal distinguishes Brutus from his peaceful control")
def test_only_goal_changes() -> None:
    armed = plot.build_murder_plot_state(with_plot=True)
    control = plot.build_murder_plot_state(with_plot=False)
    brutus = armed.npcs[plot.BRUTUS_UUID]
    assert opportunity.get_opportunity_clause(brutus, armed) is None
    excluded: dict = {"life_goal": True, "values_vector": {"uuid"}}
    assert brutus.model_dump(exclude=excluded) == control.npcs[plot.BRUTUS_UUID].model_dump(exclude=excluded)
    assert armed.world_state.threads == control.world_state.threads == []
    assert armed.knowledge_graph.all_nodes() == control.knowledge_graph.all_nodes()
    goals.promote_life_goals_on_sight(armed)
    goals.promote_life_goals_on_sight(control)
    assert brutus.tactical_goal is not None
    assert brutus.tactical_goal.target_uuid == plot.MARCUS_UUID
    assert control.npcs[plot.BRUTUS_UUID].tactical_goal is None
