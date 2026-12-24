"""Retaliation: NPCs whose mood turned hostile during the exchange may strike the player first."""

from __future__ import annotations

import asyncio
from collections.abc import Set as AbstractSet
from uuid import UUID

from cast.director.dialogue import actor_reply_entry, combat_status_hint
from cast.npc import common as npc_common
from cast.npc.dice import ContestType, aggression_roll_to_dict, contest_roll_to_dict, roll_aggression
from cast.performers.actor import Actor
from cast.schemas.turn_outputs import DialogueEntry
from llm.turn_event_logger import record_turn_event
from models.game_state import GameState
from models.npc_card import NPCCard


class RetaliationHandler:
    """Checks for and executes NPC retaliations after dialogue."""

    def __init__(self, game_state: GameState, actors: dict[UUID, Actor]) -> None:
        self._gs = game_state
        self._actors = actors

    async def check_retaliation(
        self,
        mood_snapshot: dict[UUID, str],
        skip_uuids: AbstractSet[UUID] = frozenset(),
        force_uuids: AbstractSet[UUID] = frozenset(),
    ) -> list[DialogueEntry]:
        """Roll aggression for NPCs whose mood changed and return their Actor retaliation entries.

        ``skip_uuids``: NPCs whose dialogue already resolved a combat contest (a
        second prompt would be redundant). ``force_uuids``: NPCs the Director pushed
        past the threshold, rolled even with no mood delta — otherwise a repeat
        assault on an already-"threatened" guard never gets a counter-attack.
        """
        npcs = self._gs.npcs
        # One strike per name: twins of an NPC that already fought stay out of it.
        spent_names = {npcs[uid].name.lower() for uid in skip_uuids if uid in npcs}
        strikes: list[tuple[Actor, NPCCard, str]] = []
        for npc_uuid, actor in self._actors.items():
            npc = npcs.get(npc_uuid)
            if npc is None or npc_uuid in skip_uuids or npc.name.lower() in spent_names:
                continue
            if npc_uuid not in force_uuids and npc.current_mood == mood_snapshot.get(npc_uuid, "neutral"):
                continue
            prompt = _roll_strike(npc)
            if prompt is not None:
                spent_names.add(npc.name.lower())
                strikes.append((actor, npc, prompt))
        return await asyncio.gather(*(actor_reply_entry(*strike, self._gs) for strike in strikes))


def _roll_strike(npc: NPCCard) -> str | None:
    """Roll whether *npc* attacks and how it lands; return the Actor prompt, or ``None`` when it holds back."""
    aggression = roll_aggression(npc.current_mood)
    if aggression is None:
        return None
    record_turn_event(
        "dice_aggression",
        {**aggression_roll_to_dict(aggression), "npc_name": npc.name},
        npc_id=npc.uuid,
    )
    if not aggression.will_attack:
        return None
    roll = npc_common.roll_skill_contest(ContestType.COMBAT, (None, npc), default_skill=3)
    record_turn_event("dice_combat", {**contest_roll_to_dict(roll), "npc_name": npc.name}, npc_id=npc.uuid)
    return (
        f"{npc.name} retaliates against the player!\n\n"
        f"[DICE ROLL: player {roll.actor_roll} vs NPC {roll.target_roll}+{roll.target_bonus}]\n"
        f"OUTCOME: {roll.description}\n"
        "You MUST narrate this outcome. The NPC attacks FIRST — "
        f"they are the aggressor now. Do NOT override the dice result.{combat_status_hint(roll.outcome)}"
    )
