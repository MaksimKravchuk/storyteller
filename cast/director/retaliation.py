"""NPC retaliation helpers for Director."""

from __future__ import annotations

import asyncio
from typing import Any, NamedTuple
from uuid import UUID

from cast.npc.dice import (
    ContestRoll,
    ContestType,
    aggression_roll_to_dict,
    contest_roll_to_dict,
    roll_aggression,
)
from cast.npc import common as npc_common
from cast.director.dialogue_helpers import actor_reply_entry, combat_status_hint
from llm.turn_event_logger import record_turn_event
from models.game_state import GameState


class RetaliationWork(NamedTuple):
    """Pre-computed data for a single NPC retaliation."""

    npc: Any
    actor: Any
    retaliation_input: str


class _RetaliationGates(NamedTuple):
    """Per-turn filters shared across every NPC the retaliation phase examines."""

    mood_snapshot: dict[UUID, str]
    retaliated_names: set[str]
    force_uuids: set[UUID]


class RetaliationHandler:
    """Checks for and executes NPC retaliations after dialogue."""

    def __init__(self, game_state: GameState, actors: dict[UUID, Any]) -> None:
        self._gs = game_state
        self._actors = actors

    async def check_retaliation(
        self,
        mood_snapshot: dict[UUID, str],
        skip_uuids: set[UUID] | None = None,
        force_uuids: set[UUID] | None = None,
    ) -> list[dict[str, Any]]:
        """Roll aggression for NPCs whose mood changed and return their Actor retaliation entries.

        ``skip_uuids``: NPCs whose dialogue already resolved a combat contest (a
        second prompt would be redundant). ``force_uuids``: NPCs the Director pushed
        past the threshold, rolled even with no mood delta — otherwise a repeat
        assault on an already-"threatened" guard never gets a counter-attack.
        """
        skip = skip_uuids or set()
        gates = _RetaliationGates(
            mood_snapshot=mood_snapshot,
            retaliated_names=self._seed_retaliated_names(skip),
            force_uuids=force_uuids or set(),
        )
        work_items = self._collect_work(skip, gates)
        return list(
            await asyncio.gather(
                # npc_uuid on each entry pins summarize_retaliations' memory to the retaliator
                *(actor_reply_entry(wi.actor, wi.npc, wi.retaliation_input, self._gs) for wi in work_items),
            )
        )

    def _seed_retaliated_names(self, skip: set[UUID]) -> set[str]:
        """Pre-seed the dedup set with skipped NPCs' names so same-name twins also skip."""
        retaliated_names: set[str] = set()
        for skipped_uuid in skip:
            skipped_npc = self._gs.npcs.get(skipped_uuid)
            if skipped_npc:
                retaliated_names.add(skipped_npc.name.lower())
        return retaliated_names

    def _collect_work(
        self,
        skip: set[UUID],
        gates: _RetaliationGates,
    ) -> list[RetaliationWork]:
        """Build retaliation work items for every NPC that still qualifies."""
        work_items: list[RetaliationWork] = []
        for npc_uuid, actor in self._actors.items():
            if npc_uuid in skip:
                continue
            work = _build_retaliation_work(npc_uuid, actor, self._gs, gates)
            if work is not None:
                work_items.append(work)
        return work_items


def _build_retaliation_work(
    npc_uuid: UUID,
    actor: Any,
    game_state: GameState,
    gates: _RetaliationGates,
) -> RetaliationWork | None:
    """Check if an NPC should retaliate and build work item if so."""
    npc = game_state.npcs.get(npc_uuid)
    if not npc or npc.name.lower() in gates.retaliated_names:
        return None
    force_roll = npc_uuid in gates.force_uuids
    if not force_roll and npc.current_mood == gates.mood_snapshot.get(npc_uuid, "neutral"):
        return None

    aggression = roll_aggression(npc.current_mood)
    if aggression is None:
        return None
    record_turn_event(
        "dice_aggression",
        {**aggression_roll_to_dict(aggression), "npc_name": npc.name},
        npc_id=npc_uuid,
    )
    if not aggression.will_attack:
        return None
    gates.retaliated_names.add(npc.name.lower())

    contest_roll = npc_common.roll_skill_contest(ContestType.COMBAT, (None, npc), default_skill=3)
    record_turn_event(
        "dice_combat",
        {**contest_roll_to_dict(contest_roll), "npc_name": npc.name},
        npc_id=npc_uuid,
    )
    return RetaliationWork(npc, actor, _format_retaliation_input(npc.name, contest_roll))


def _format_retaliation_input(npc_name: str, contest_roll: ContestRoll) -> str:
    """Build the Actor prompt text for an NPC retaliation."""
    return (
        "{0} retaliates against the player!\n\n"
        "[DICE ROLL: player {1} vs "
        "NPC {2}+{3}]\n"
        "OUTCOME: {4}\n"
        "You MUST narrate this outcome. The NPC attacks FIRST — "
        "they are the aggressor now. Do NOT override the dice result.{5}"
    ).format(
        npc_name,
        contest_roll.actor_roll,
        contest_roll.target_roll,
        contest_roll.target_bonus,
        contest_roll.description,
        combat_status_hint(contest_roll.outcome),
    )
