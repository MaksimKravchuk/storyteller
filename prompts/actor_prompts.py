"""Locale-aware prompt bundle of the Actor (NPC dialogue); the text lives in ``prompts/<lang>/actor.md``."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

from models.goal import OffSceneOutcomeKind
from prompts.base_template import PromptTemplate
from prompts.loader import PromptFile, make_bundle_lookup


@dataclass(frozen=True)
class ActorPrompts:
    """Actor prompts of one locale.

    ``system_dialogue`` answers the player, ``system_action`` drives autonomous turns; both share the
    ``shared`` sections up to the output contract. A ``goal_coaching_*`` bank is picked by goal kind and
    fills ``{goal_coaching}`` in the ``goal`` section.
    """

    system_dialogue: PromptTemplate
    system_action: PromptTemplate
    goal_coaching_hostile: str
    goal_coaching_social: str
    goal_coaching_avoid: str
    goal_coaching_recovery: str
    offscreen_outcomes: Mapping[OffSceneOutcomeKind, str]


def _build(prompts: PromptFile) -> ActorPrompts:
    return ActorPrompts(
        system_dialogue=prompts.template("shared", "system_dialogue"),
        system_action=prompts.template("shared", "system_action"),
        goal_coaching_hostile=prompts.text("goal_coaching_hostile"),
        goal_coaching_social=prompts.text("goal_coaching_social"),
        goal_coaching_avoid=prompts.text("goal_coaching_avoid"),
        goal_coaching_recovery=prompts.text("goal_coaching_recovery"),
        offscreen_outcomes={
            OffSceneOutcomeKind(kind): text for kind, text in prompts.texts("offscreen_outcomes").items()
        },
    )


get_actor_prompts = make_bundle_lookup("actor", _build)
