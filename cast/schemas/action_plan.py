"""Typed action-routing schemas used by the Director.

The Director classifies each player turn by calling exactly one of the
provider tools derived from these Pydantic models.
:data:`ActionPlan` is a ``Annotated[Union[...], Field(discriminator)]``
over eight verb-specific shapes; :class:`ClarificationRequest` is a
separate return type the Director short-circuits on when the LLM needs
more info from the player.
"""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

# Category literal for contested checks. Exposed so test fixtures and
# external consumers can annotate their own types.
ContestType = Literal["combat", "persuasion", "deception", "intimidation", "stealth"]

# Delegate labels the LLM may hand work off to. Kept closed so the
# provider rejects typos at the tool-schema layer.
Delegate = Literal[
    "scene_builder",
    "narrator",
    "actor",
    "npc_generator",
    "item_generator",
]


class Contest(BaseModel):
    """A contested check (combat / persuasion / ...) against a target.

    Only :class:`TalkPlan` and :class:`InteractPlan` carry this; for every
    other verb the field is absent from the tool schema entirely.
    """

    model_config = ConfigDict(extra="forbid")

    type: ContestType
    target: str = Field(description="NPC name the check is resolved against.")


class _PlanBase(BaseModel):
    """Fields shared across every action verb.

    Kept separate from the verb classes so the discriminator on
    :data:`cast.schemas.action_plan.ActionPlan` is the ``action_type``
    literal alone — Pydantic's discriminated union cannot disambiguate
    by anything else.
    """

    model_config = ConfigDict(extra="forbid")

    intent: str = Field(
        description=("One-sentence, faithful restatement of the player's stated goal. Not your interpretation of it."),
    )
    observable_action: str | None = Field(
        default=None,
        description="What witnesses perceive. Empty if hidden. Null only for verbatim public speech.",
    )
    inspection: str = Field(
        default="",
        description="Item shown up close to addressed NPCs, player for their view of clothing, else empty.",
    )
    delegate_to: list[Delegate] = Field(
        default_factory=list,
        description="Specialist agents the Director should invoke this turn.",
    )
    time_cost_override: float | None = Field(
        default=None,
        description=(
            "Override the default turn cost in hours. Leave null unless the "
            "default is clearly wrong for this specific action."
        ),
    )


class MovePlan(_PlanBase):
    """The player moves through the scene or to a nearby location."""

    action_type: Literal["MOVE"] = "MOVE"
    direction: str = Field(
        description=("Target location or direction as the player expressed it (e.g. 'market', 'north', 'upstairs')."),
    )
    targets: list[str] = Field(
        default_factory=list,
        description="NPC names the player intends to approach, if any.",
    )
    is_aggressive: bool = False


class _SocialPlan(_PlanBase):
    depart_to: str | None = Field(
        default=None,
        description="Destination if the player also leaves this scene now. Null for questions, plans or local actions.",
    )


class TalkPlan(_SocialPlan):
    """The player addresses one or more NPCs."""

    action_type: Literal["TALK"] = "TALK"
    targets: list[str] = Field(description="NPC names the player addresses this turn.")
    is_aggressive: bool = False
    contest: Contest | None = None


class ExaminePlan(_PlanBase):
    """The player looks closely at a specific object, item, or NPC feature."""

    action_type: Literal["EXAMINE"] = "EXAMINE"
    targets: list[str] = Field(description="Object, item, or NPC names the player examines.")


class InteractPlan(_SocialPlan):
    """The player physically interacts with an object, item, or NPC."""

    action_type: Literal["INTERACT"] = "INTERACT"
    targets: list[str] = Field(description="Object or NPC names the player interacts with.")
    is_aggressive: bool = False
    contest: Contest | None = None


class SleepPlan(_PlanBase):
    """The player sleeps, waits a long time, or otherwise ends the scene."""

    action_type: Literal["SLEEP"] = "SLEEP"


class WaitPlan(_PlanBase):
    """The player passes the turn without acting."""

    action_type: Literal["WAIT"] = "WAIT"
    wait_reason: str | None = Field(
        default=None,
        description=(
            "Why the player is waiting (e.g. 'voluntary', 'stunned'). "
            "Set by the forced-wait short-circuit; otherwise leave null."
        ),
    )


class ExplorePlan(_PlanBase):
    """The player looks around or surveys their surroundings (no move)."""

    action_type: Literal["EXPLORE"] = "EXPLORE"
    targets: list[str] = Field(
        default_factory=list,
        description="Specific things the player is scanning for, if any.",
    )


class OtherPlan(_PlanBase):
    """Catch-all for actions that do not fit any named verb."""

    action_type: Literal["OTHER"] = "OTHER"
    reason: str = Field(
        description=("Short explanation of what the player is attempting, for the narrator to improvise around."),
    )
    targets: list[str] = Field(default_factory=list)
    is_aggressive: bool = False


ActionPlan = Annotated[
    MovePlan | TalkPlan | ExaminePlan | InteractPlan | SleepPlan | WaitPlan | ExplorePlan | OtherPlan,
    Field(discriminator="action_type"),
]


class ClarificationRequest(BaseModel):
    """Returned when the LLM cannot route an action without more info.

    Not part of :data:`ActionPlan` — the Director branches on type and
    short-circuits the turn, returning the question to the player
    without advancing the game clock.
    """

    model_config = ConfigDict(extra="forbid")

    question: str = Field(description="Question to ask the player, phrased in their language.")
    reason: str = Field(
        default="",
        description=("Short rationale for the ambiguity (e.g. 'two NPCs named Marcus'). Not shown to the player."),
    )
