"""Module-level Actor helpers: memory rendering and the gated goal/off-scene-outcome prompt vars."""

from __future__ import annotations

from cast.npc.goals import select_active_goal
from knowledge.node import KnowledgeNode
from models.goal import Goal, GoalKind, OffSceneOutcome
from models.npc_card import NPCCard
from prompts.actor_prompts import get_actor_prompts

_MEMORY_TEXT_MAX_CHARS = 200

_GOAL_NO_LAST_ACTION = "(none yet)"
_GOAL_NO_PROGRESS = "  (no notes yet — this is your first turn pursuing this goal)"
_GOAL_UNKNOWN_TARGET = "(unspecified)"

_HOSTILE_GOAL_KINDS: frozenset[GoalKind] = frozenset(
    (
        GoalKind.KILL,
        GoalKind.PURSUE,
        GoalKind.DEFEND,
        GoalKind.FLEE,
        GoalKind.FLEE_SCENE,
    ),
)

_RECOVERY_GOAL_KINDS: frozenset[GoalKind] = frozenset(
    (
        GoalKind.REST,
        GoalKind.EAT,
    ),
)


def format_past_memories(memories: list[KnowledgeNode]) -> str:
    """Render a newline-joined bullet list of memory texts, truncated for prompt safety."""
    lines: list[str] = []
    for memory in memories:
        text = memory.text
        if len(text) > _MEMORY_TEXT_MAX_CHARS:
            text = "{0}...".format(text[: _MEMORY_TEXT_MAX_CHARS - 3])
        lines.append("- {0}".format(text))
    return "\n".join(lines)


def _format_goal_progress(notes: list[str]) -> str:
    if not notes:
        return _GOAL_NO_PROGRESS
    return "\n".join("  - {0}".format(note) for note in notes)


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


def _goal_section_vars(goal: Goal, target_name: str | None, language: str) -> dict[str, str]:
    return {
        "goal_kind": goal.kind.value,
        "goal_target": target_name or _GOAL_UNKNOWN_TARGET,
        "goal_turns_pursued": str(goal.turns_pursued),
        "goal_description": goal.description,
        "goal_last_action": goal.last_attempted_action or _GOAL_NO_LAST_ACTION,
        "goal_progress_notes": _format_goal_progress(goal.progress_notes),
        "goal_coaching": _goal_coaching(goal.kind, language),
    }


def format_offscreen_outcome(outcome: OffSceneOutcome, language: str) -> str:
    """Render a structured off-scene outcome as a localized sentence (``{detail}`` = target or description)."""
    template = get_actor_prompts(language).offscreen_outcomes[outcome.kind]
    return template.format(detail=outcome.detail)


def goal_outcome_var(npc: NPCCard, language: str) -> str | None:
    """Return the localized off-scene outcome for the NPC's life goal, or ``None``.

    Read off ``life_goal`` regardless of the active goal, so completed or masked goals still surface.
    """
    goal = npc.life_goal
    if goal is None or goal.last_outcome is None:
        return None
    return format_offscreen_outcome(goal.last_outcome, language)


def goal_prompt_vars(
    npc: NPCCard,
    target_name: str | None,
    language: str,
) -> dict[str, str] | None:
    """Return Actor-prompt vars for the NPC's active goal (tactical over life), or ``None`` to drop the section."""
    goal = select_active_goal(npc)
    if goal is None:
        return None
    return _goal_section_vars(goal, target_name, language)
