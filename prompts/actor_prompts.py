"""Prompt templates for the Actor agent (NPC dialogue).

The text lives in ``prompts/en/actor.md`` and ``prompts/ru/actor.md``;
this module loads it and exposes the locale-aware :func:`get_actor_prompts`
lookup. Both output modes share the ``shared`` block's sections up to the
output contract.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from types import MappingProxyType

from models.goal import OffSceneOutcomeKind
from prompts.base_template import PromptTemplate
from prompts.loader import PromptFile, load_prompts
from prompts.locales import Locale, make_locale_lookup


def _outcomes(prompt_file: PromptFile) -> MappingProxyType[OffSceneOutcomeKind, str]:
    # ``{detail}`` is a data slot (target name / goal description); kinds without a slot ignore it.
    texts = prompt_file.texts("offscreen_outcomes")
    return MappingProxyType({OffSceneOutcomeKind(kind): text for kind, text in texts.items()})


_EN = load_prompts("actor", "en")
_RU = load_prompts("actor", "ru")
_SHARED = "shared"

ACTOR_SYSTEM_DIALOGUE = _EN.template(_SHARED, "system_dialogue")
ACTOR_SYSTEM_ACTION = _EN.template(_SHARED, "system_action")
ACTOR_SYSTEM_DIALOGUE_RU = _RU.template(_SHARED, "system_dialogue")
ACTOR_SYSTEM_ACTION_RU = _RU.template(_SHARED, "system_action")

# Goal coaching banks, selected by GoalKind category in cast.performers.actor_config._goal_coaching
# and interpolated into the ``goal`` section as {goal_coaching}.
GOAL_COACHING_HOSTILE = _EN.text("goal_coaching_hostile")
GOAL_COACHING_SOCIAL = _EN.text("goal_coaching_social")
GOAL_COACHING_AVOID = _EN.text("goal_coaching_avoid")
GOAL_COACHING_RECOVERY = _EN.text("goal_coaching_recovery")
GOAL_COACHING_HOSTILE_RU = _RU.text("goal_coaching_hostile")
GOAL_COACHING_SOCIAL_RU = _RU.text("goal_coaching_social")
GOAL_COACHING_AVOID_RU = _RU.text("goal_coaching_avoid")
GOAL_COACHING_RECOVERY_RU = _RU.text("goal_coaching_recovery")

OFFSCREEN_OUTCOME_TEMPLATES: Mapping[OffSceneOutcomeKind, str] = _outcomes(_EN)
OFFSCREEN_OUTCOME_TEMPLATES_RU: Mapping[OffSceneOutcomeKind, str] = _outcomes(_RU)


@dataclass(frozen=True)
class ActorPrompts:
    """Per-locale Actor prompt bundle.

    Two system templates cover the two output modes:
    ``system_dialogue`` for player-facing NPC responses,
    ``system_action`` for autonomous NPC turns. The three
    ``goal_coaching_*`` strings are the locale's coaching banks, selected
    by GoalKind category and interpolated into the ``goal`` section.
    """

    system_dialogue: PromptTemplate
    system_action: PromptTemplate
    goal_coaching_hostile: str
    goal_coaching_social: str
    goal_coaching_avoid: str
    goal_coaching_recovery: str
    offscreen_outcomes: Mapping[OffSceneOutcomeKind, str]


get_actor_prompts = make_locale_lookup(
    {
        Locale.ENGLISH: ActorPrompts(
            system_dialogue=ACTOR_SYSTEM_DIALOGUE,
            system_action=ACTOR_SYSTEM_ACTION,
            goal_coaching_hostile=GOAL_COACHING_HOSTILE,
            goal_coaching_social=GOAL_COACHING_SOCIAL,
            goal_coaching_avoid=GOAL_COACHING_AVOID,
            goal_coaching_recovery=GOAL_COACHING_RECOVERY,
            offscreen_outcomes=OFFSCREEN_OUTCOME_TEMPLATES,
        ),
        Locale.RUSSIAN: ActorPrompts(
            system_dialogue=ACTOR_SYSTEM_DIALOGUE_RU,
            system_action=ACTOR_SYSTEM_ACTION_RU,
            goal_coaching_hostile=GOAL_COACHING_HOSTILE_RU,
            goal_coaching_social=GOAL_COACHING_SOCIAL_RU,
            goal_coaching_avoid=GOAL_COACHING_AVOID_RU,
            goal_coaching_recovery=GOAL_COACHING_RECOVERY_RU,
            offscreen_outcomes=OFFSCREEN_OUTCOME_TEMPLATES_RU,
        ),
    }
)
