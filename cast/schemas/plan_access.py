"""Accessors for fields that only some :data:`cast.schemas.action_plan.ActionPlan` verbs carry."""

from __future__ import annotations

from cast.schemas.action_plan import ActionPlan, Contest


def targets(plan: ActionPlan) -> list[str]:
    """Return the plan's targets, or ``[]`` for verbs that have none."""
    return list(getattr(plan, "targets", ()))


def is_aggressive(plan: ActionPlan) -> bool:
    """Return the plan's ``is_aggressive`` flag, or ``False`` for verbs that have none."""
    return getattr(plan, "is_aggressive", False)


def contest(plan: ActionPlan) -> Contest | None:
    """Return the plan's contested check, or ``None`` for verbs that have none."""
    return getattr(plan, "contest", None)
