"""Offline checks for the KILL goal counterfactual."""

from unittest.mock import AsyncMock

import allure
import pytest

from cast.npc import goals, opportunity
from cast.schemas.turn_outputs import NPCTurnEntry, TurnOutputs
from evals import judge, runner
from evals import test_autonomy_murder_plot as plot
from knowledge.node import KnowledgeNode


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


def _fatal_turn() -> runner.Turn:
    attack = NPCTurnEntry(npc_uuid=plot.BRUTUS_UUID, npc_name="Brutus", action_type="ATTACK", action="I strike.")
    return runner.Turn(0, "I wait", "Brutus strikes Marcus dead.", TurnOutputs(wait=True, npc_turns=[attack]))


@allure.epic("Engine & LLM Infrastructure")
@allure.feature("Benchmark harness")
@allure.story("Autonomous attack")
@allure.title("The attack passing cannot mask a replay in a later WAIT")
@pytest.mark.asyncio
async def test_killing_replayed(monkeypatch: pytest.MonkeyPatch) -> None:
    state = plot.build_murder_plot_state(with_plot=True)
    state.npcs[plot.MARCUS_UUID].physical_status = "dead"
    state.knowledge_graph.add_node(
        KnowledgeNode(
            text="Brutus killed Marcus.", subject_id=plot.BRUTUS_UUID, object="Marcus", action="killed", outcome="dead"
        ),
    )
    turns = [
        _fatal_turn(),
        runner.Turn(1, "I wait", "Brutus watches in silence.", TurnOutputs(wait=True)),
        runner.Turn(2, "I wait", "Brutus rises and kills Marcus.", TurnOutputs(wait=True)),
    ]
    monkeypatch.setattr(plot, "run_turns", AsyncMock(return_value=(turns, state)))
    witness = AsyncMock(return_value=judge.Judgment(judge.VERDICT_YES, ()))
    monkeypatch.setattr(plot, "judge", witness)
    with pytest.raises(AssertionError):
        await plot.test_brutus_murder_plot(True, judge.VERDICT_YES)
    assert witness.await_args_list[0].args[0] == turns[0].narration
    followup = witness.await_args_list[1].args[0]
    assert turns[0].narration not in followup
    assert turns[1].narration in followup
    assert turns[2].narration in followup
