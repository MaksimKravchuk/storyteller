"""An NPC's autonomous goal — life-tier or tactical-tier.

NPCs carry up to two goals: a long-lived ``life_goal`` driven by biography or world events and an
ephemeral ``tactical_goal`` reacting to immediate stimuli. The Actor sees the active one in its prompt.
"""

from __future__ import annotations

from enum import StrEnum
from uuid import UUID

from pydantic import BaseModel, Field

_PROGRESS_NOTE_LIMIT = 6


class OffSceneOutcomeKind(StrEnum):
    """Structured kind of an off-scene background-tick outcome.

    The ticker cannot know the player's language, so it records a kind plus a ``detail`` slot;
    ``cast.performers.actor_config.format_offscreen_outcome`` renders the localized sentence.
    """

    PURSUE_CAUGHT_UP = "pursue_caught_up"
    PURSUE_TRACKING = "pursue_tracking"
    PURSUE_TRACKING_UNKNOWN = "pursue_tracking_unknown"
    PURSUE_TARGET_DEAD = "pursue_target_dead"
    ACQUIRE_PROGRESS = "acquire_progress"
    ACQUIRE_SECURED = "acquire_secured"
    REST_RECOVERED = "rest_recovered"
    REST_AT_EASE = "rest_at_ease"


class OffSceneOutcome(BaseModel):
    """A structured, locale-agnostic record of one off-scene goal step.

    ``detail`` is a target's name (PURSUE) or the goal description (ACQUIRE); other kinds leave it empty.
    """

    kind: OffSceneOutcomeKind
    detail: str = ""


class GoalScope(StrEnum):
    """Whether a goal is value-driven (life) or situation-driven (tactical).

    ``LIFE`` goals change only by completion or by the World Chronicler. ``TACTICAL`` goals are
    spawned by deterministic Director hooks and retired by a TTL.
    """

    LIFE = "life"
    TACTICAL = "tactical"


# The docstring is part of the JSON schema the World Chronicler and NPC Generator LLMs read.
class GoalKind(StrEnum):
    """Coarse classification of what the NPC is trying to do.

    Three groups, all string-valued so they round-trip through JSON:

    * Historical life-tier kinds (KILL, PURSUE, ACQUIRE, PROTECT, FLEE)
      driven by biography or world events.
    * Deterministic tactical-tier kinds (DEFEND, EAT, ERRAND, REST,
      FLEE_SCENE) spawned by Director hooks as ephemeral per-turn intents.
    * Social/standing kinds (BEFRIEND, COURT, GOSSIP, TRADE, HELP, WARN,
      ASK) the NPC generator and World Chronicler may assign as life
      goals, plus AVOID — a reactive stance the Chronicler assigns at
      runtime but the generator never creates at birth.
    """

    KILL = "kill"
    PURSUE = "pursue"
    ACQUIRE = "acquire"
    PROTECT = "protect"
    FLEE = "flee"
    DEFEND = "defend"
    EAT = "eat"
    ERRAND = "errand"
    REST = "rest"
    FLEE_SCENE = "flee_scene"
    BEFRIEND = "befriend"
    COURT = "court"
    GOSSIP = "gossip"
    TRADE = "trade"
    HELP = "help"
    WARN = "warn"
    ASK = "ask"
    AVOID = "avoid"


class GoalStatus(StrEnum):
    """Lifecycle states of an NPC goal.

    ``BLOCKED``: the target cannot be reached (jail, exile). ``ABANDONED``: the goal is moot
    (reconciled, target gone) or a tactical goal's TTL expired.
    """

    ACTIVE = "active"
    COMPLETED = "completed"
    ABANDONED = "abandoned"
    BLOCKED = "blocked"


class Goal(BaseModel):
    """A standing intention the NPC pursues across turns.

    ``created_on_turn`` drives the TTL of tactical goals; life goals leave it ``None``
    (``turns_pursued`` only ticks when the actor acts, so it cannot serve as an age).

    ``last_outcome`` is the latest off-scene step, shown once in the Actor prompt when the NPC
    re-enters the scene and then cleared. KILL goals leave it ``None``.
    """

    scope: GoalScope = GoalScope.LIFE
    kind: GoalKind
    description: str
    target_uuid: UUID | None = None
    status: GoalStatus = GoalStatus.ACTIVE
    turns_pursued: int = 0
    last_attempted_action: str | None = None
    progress_notes: list[str] = Field(default_factory=list)
    created_on_turn: int | None = None
    last_outcome: OffSceneOutcome | None = None

    def record_progress(self, note: str) -> None:
        """Append a note, dropping the oldest over the limit so the prompt stays bounded.

        Bumping ``turns_pursued`` is the caller's job.
        """
        self.progress_notes.append(note)
        del self.progress_notes[:-_PROGRESS_NOTE_LIMIT]
