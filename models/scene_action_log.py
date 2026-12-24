"""Per-scene action log for NPC short-term memory.

NPCs see a chronological render of :attr:`models.game_state.GameState.scene_action_log` every turn.
At scene swap :func:`knowledge.scene_consolidation.consolidate_scene` turns it into long-term memory.
"""

from __future__ import annotations

from enum import StrEnum
from itertools import takewhile
from typing import Any
from uuid import UUID

from pydantic import Field, model_validator

from models.base_model import StorytellerBase


class ActorKind(StrEnum):
    """Origin of a scene-log entry."""

    PLAYER = "player"
    NPC = "npc"
    EVENT = "event"


class SceneActionEntry(StorytellerBase):
    """One chronological event in the current scene.

    ``description`` is what the NPC sees and what the consolidator stores. ``significant`` entries
    become individual long-term nodes at scene end, on top of the per-NPC summary, unless a hook
    already wrote the node and set ``metadata["already_persisted"]``.
    """

    actor_kind: ActorKind
    actor_uuid: UUID | None = None
    actor_name: str
    action_type: str
    description: str
    target_uuid: UUID | None = None
    target_name: str | None = None
    game_clock: float
    significant: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def _check_actor_identity(self) -> SceneActionEntry:
        """PLAYER / NPC entries carry the actor's UUID; EVENT entries are anonymous.

        Also runs when a stored row is loaded, so a corrupted one is rejected there. A blank
        ``actor_name`` is allowed for PLAYER / NPC: every consumer has a fallback label.
        """
        if self.actor_kind is ActorKind.EVENT:
            if self.actor_uuid is not None or self.actor_name:
                raise ValueError("EVENT entries must have actor_uuid=None and an empty actor_name")
            return self
        if self.actor_uuid is None:
            raise ValueError(f"{self.actor_kind.value} entries require a non-null actor_uuid")
        return self


def this_turn_npc_replies(scene_action_log: list[SceneActionEntry]) -> list[SceneActionEntry]:
    """Return the NPC ``TALK`` entries logged after the player's latest action."""
    this_turn = takewhile(lambda entry: entry.actor_kind != ActorKind.PLAYER, reversed(scene_action_log))
    replies = [entry for entry in this_turn if entry.actor_kind == ActorKind.NPC and entry.action_type == "TALK"]
    return replies[::-1]
