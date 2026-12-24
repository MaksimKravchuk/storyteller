"""Actor prompt vars: memory rendering and the gated goal/off-scene-outcome."""

from __future__ import annotations

from cast.npc.goals import select_active_goal
from knowledge.node import KnowledgeNode
from models.goal import GoalKind
from models.npc_card import NPCCard
from prompts.actor_prompts import get_actor_prompts

_MEMORY_TEXT_MAX_CHARS = 200

_HOSTILE_GOAL_KINDS = frozenset(
    (GoalKind.KILL, GoalKind.PURSUE, GoalKind.DEFEND, GoalKind.FLEE, GoalKind.FLEE_SCENE),
)
_RECOVERY_GOAL_KINDS = frozenset((GoalKind.REST, GoalKind.EAT))


def format_past_memories(memories: list[KnowledgeNode]) -> str:
    """Render a newline-joined bullet list of memory texts, truncated for prompt safety."""
    lines: list[str] = []
    for memory in memories:
        text = memory.text
        if len(text) > _MEMORY_TEXT_MAX_CHARS:
            text = f"{text[: _MEMORY_TEXT_MAX_CHARS - 3]}..."
        lines.append(f"- {text}")
    return "\n".join(lines)


def _goal_coaching(kind: GoalKind, language: str) -> str:
    """Return the locale's coaching text for *kind*'s behavioural category.

    Combat kinds escalate STEALTH→ATTACK, AVOID disengages, REST/EAT conserve
    (a wounded in-scene NPC is not told to socialize), everything else is social.
    """
    prompts = get_actor_prompts(language)
    if kind in _HOSTILE_GOAL_KINDS:
        return prompts.goal_coaching_hostile
    if kind is GoalKind.AVOID:
        return prompts.goal_coaching_avoid
    if kind in _RECOVERY_GOAL_KINDS:
        return prompts.goal_coaching_recovery
    return prompts.goal_coaching_social


def goal_prompt_vars(npc: NPCCard, target_name: str | None, language: str) -> dict[str, str]:
    """Return Actor-prompt vars for the NPC's active goal (tactical over life); empty drops the section."""
    goal = select_active_goal(npc)
    if goal is None:
        return {}
    notes = "\n".join(f"  - {note}" for note in goal.progress_notes)
    return {
        "goal_kind": goal.kind.value,
        "goal_target": target_name or "(unspecified)",
        "goal_turns_pursued": str(goal.turns_pursued),
        "goal_description": goal.description,
        "goal_last_action": goal.last_attempted_action or "(none yet)",
        "goal_progress_notes": notes or "  (no notes yet — this is your first turn pursuing this goal)",
        "goal_coaching": _goal_coaching(goal.kind, language),
    }


def goal_outcome_var(npc: NPCCard, language: str) -> str | None:
    """Return the localized off-scene outcome for the NPC's life goal, or ``None``.

    Read off ``life_goal`` regardless of the active goal, so completed or masked goals still surface.
    """
    outcome = npc.life_goal.last_outcome if npc.life_goal else None
    if outcome is None:
        return None
    return get_actor_prompts(language).offscreen_outcomes[outcome.kind].format(detail=outcome.detail)
