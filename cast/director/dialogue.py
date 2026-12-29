"""Dialogue with the addressed NPCs, the memories it leaves, and who is on stage to answer."""

from __future__ import annotations

import asyncio
import random
from collections.abc import Callable
from typing import NamedTuple
from uuid import UUID

from cast.director import witness
from cast.npc import common as npc_common
from cast.npc import emotional_memory, known_npcs
from cast.npc.dice import ContestOutcome, ContestRoll, ContestType, contest_roll_to_dict
from cast.performers.actor import Actor
from cast.performers.item_generator import ItemGenerator
from cast.performers.npc_generator import NPCGenerator
from cast.scene import log as scene_log
from cast.scene import residents
from cast.schemas.action_plan import Contest
from cast.schemas.actor_reply import ActorReply
from cast.schemas.turn_outputs import DialogueEntry
from knowledge import charge as charge_presets
from knowledge import salience as salience_presets
from knowledge.memory import DialoguePair, MemoryManager
from knowledge.memory_slots import MemorySlots
from llm.turn_event_logger import record_turn_event
from models.game_state import GameState
from models.inventory import PhysicalItem, inventory_entries, visible
from models.npc_card import NPCCard
from models.scene import SceneNPC


class _Address(NamedTuple):
    """One addressed NPC: who answers, what they are told, and the contest already rolled against them."""

    npc: NPCCard
    actor: Actor
    action_text: str
    contest_roll: ContestRoll | None


def combat_status_hint(outcome: ContestOutcome) -> str:
    """Return a status-update hint when the target is injured in combat."""
    if outcome in (ContestOutcome.ACTOR_SUCCEEDS, ContestOutcome.ACTOR_DOMINATES):
        return (
            "\nThe NPC is injured. Update their physical status to reflect the injury. "
            "Append [STATUS: <description>] at the end of your response."
        )
    return ""


def build_contested_action(
    player_action: str,
    npc: NPCCard,
    is_aggressive: bool = False,
    contest: Contest | None = None,
    _rng: random.Random | None = None,
) -> tuple[str, ContestRoll | None]:
    """Roll the contest the action calls for and return the Actor's action text with the roll.

    Aggression always rolls COMBAT; otherwise the plan's ``contest`` decides; without one there is no roll.
    """
    if is_aggressive:
        contest_type, default_skill = ContestType.COMBAT, 3
    elif contest is not None:
        contest_type, default_skill = ContestType(contest.type), 0
    else:
        return player_action, None
    roll = npc_common.roll_skill_contest(contest_type, (None, npc), default_skill, _rng=_rng)
    record_turn_event(
        "dice_contest",
        {**contest_roll_to_dict(roll), "player_action": player_action, "npc_name": npc.name},
        npc_id=npc.uuid,
    )
    status_hint = combat_status_hint(roll.outcome) if contest_type is ContestType.COMBAT else ""
    text = (
        f"{player_action}\n\n"
        f"[DICE ROLL: actor {roll.actor_roll}+{roll.actor_bonus} vs "
        f"target {roll.target_roll}+{roll.target_bonus}]\n"
        f"OUTCOME: {roll.description}\n"
        f"You MUST narrate this outcome. Do NOT override the dice result.{status_hint}"
    )
    return text, roll


async def actor_reply_entry(
    actor: Actor, npc: NPCCard, input_data: str, game_state: GameState, inspection: str = ""
) -> DialogueEntry:
    """Run one Actor call for *npc* and apply the names it revealed.

    ``npc_uuid`` feeds the Narrator's known-name gate and pins retaliation memories to the speaker.
    """
    location = game_state.locations.get(npc.location_id) if npc.location_id else None
    reply: ActorReply = await actor.execute(
        input_data=input_data,
        context={
            "game_state": game_state,
            "inspection": inspection,
            "location_name": location.name if location else "this place",
        },
    )
    known_npcs.apply_revealed_reply(reply, npc.uuid, game_state)
    return DialogueEntry(npc_uuid=npc.uuid, npc_name=npc.name, response=reply.text)


class DialogueHandler:
    """Routes dialogue to Actor agents and manages scene NPCs."""

    def __init__(self, game_state: GameState, actors: dict[UUID, Actor], memory_manager: MemoryManager) -> None:
        self._gs = game_state
        self._actors = actors
        self._memory_manager = memory_manager

    async def handle_dialogue(
        self,
        player_action: str,
        target_names: list[str],
        is_aggressive: bool = False,
        contest: Contest | None = None,
        inspection: str = "",
    ) -> tuple[list[DialogueEntry], set[UUID]]:
        """Route dialogue to the targeted Actors and persist the resulting memories.

        Targeted NPCs get an LLM-summarised memory; co-witnesses get a verbatim
        overheard transcript at no LLM cost. All writes finish before returning so
        the next Actor call can read them. Returns ``(entries, combat_engaged_uuids)``;
        the latter skip a redundant retaliation prompt because their combat dice
        already resolved the aggression.
        """
        addressed = [
            _Address(
                self._gs.npcs[uid],
                self._actors[uid],
                *build_contested_action(player_action, self._gs.npcs[uid], is_aggressive, contest),
            )
            for uid in npc_common.resolve_target_uuids(target_names, self._gs)
            if uid in self._actors
        ]
        entries = await asyncio.gather(*(self._converse(address, inspection) for address in addressed))
        pairs: list[DialoguePair] = []
        for (npc, *_), entry in zip(addressed, entries, strict=True):
            # The bare utterance, not the dice-wrapped Actor text: this log is persisted.
            npc.conversation_history.append({"role": "user", "content": player_action})
            npc.conversation_history.append({"role": "assistant", "content": entry.response})
            scene_log.append_npc_dialogue(self._gs, npc, entry.response)
            pairs.append(
                (
                    npc.uuid,
                    f"Player: {player_action}\n{npc.name}: {entry.response}",
                    MemorySlots(subject=npc.name, object=self._gs.player.name, action="said"),
                )
            )
        await self._summarize(pairs, salience_presets.ROUTINE_DIALOGUE)
        npcs = [address.npc for address in addressed]
        for npc in npcs:
            witness.record_item_observations(self._memory_manager, self._gs, npc, inspection)
        witness.broadcast_cowitness_memories(self._memory_manager, self._gs, npcs, entries, player_action)
        return entries, {
            npc.uuid for npc, _, _, roll in addressed if roll is not None and roll.contest_type is ContestType.COMBAT
        }

    async def _converse(self, address: _Address, inspection: str) -> DialogueEntry:
        """Let one addressed NPC answer the player."""
        npc, _, action_text, roll = address
        # Derive mood from emotional memory before the Actor renders, so the prompt and retaliation see it.
        emotional_memory.apply_emotional_state(
            npc, self._gs.knowledge_graph, self._gs.game_clock, turn=self._gs.turn_count
        )
        prompt = [f"Player is addressing you, {npc.name}."]
        if self._gs.player.appearance:
            prompt.append(f"Player appearance: {self._gs.player.appearance}")
        worn = [
            entry.observed()
            for entry in visible(self._gs.player.inventory)
            if isinstance(entry.item, PhysicalItem) and entry.item.placement == "worn"
        ]
        if worn:
            prompt.append(f"Player is wearing: {'; '.join(worn)}")
        prompt.append(f"Player action: {action_text}")
        entry = await actor_reply_entry(address.actor, npc, "\n".join(prompt), self._gs, inspection)
        if roll:
            entry.contest_roll = (
                f"d20: actor {roll.actor_roll}+{roll.actor_bonus} vs "
                f"target {roll.target_roll}+{roll.target_bonus} → {roll.outcome.value}"
            )
        return entry

    async def summarize_retaliations(self, retaliations: list[DialogueEntry], player_action: str) -> None:
        """Persist a WITNESSED memory node for each retaliating NPC.

        Keyed on ``npc_uuid`` so ``get_memories_held_by(retaliator)`` finds the
        fight; the ``[retaliation]`` prefix separates provoked from targeted combat.
        """
        pairs: list[DialoguePair] = [
            (
                entry.npc_uuid,
                f"[retaliation] Player: {player_action}\n{entry.npc_name}: {entry.response}",
                MemorySlots(subject=entry.npc_name, object=self._gs.player.name, action="retaliated_against"),
                # Felt charge so the retaliator builds a grudge; otherwise the memory is emotionally inert.
                charge_presets.RETALIATION,
            )
            for entry in retaliations
            if entry.npc_uuid
        ]
        await self._summarize(pairs, salience_presets.RETALIATION)

    async def _summarize(self, pairs: list[DialoguePair], salience: float) -> None:
        """Turn exchanges with the player into memories pinned to the current place."""
        scene = self._gs.current_scene
        await self._memory_manager.summarize_interactions_batch(
            pairs,
            self._gs.game_clock,
            location_id=scene.location_id if scene else None,
            salience=salience,
            subject_id=self._gs.player.uuid,
        )

    def targets_match_scene_npcs(self, target_names: list[str]) -> bool:
        """Return True if any target name matches an initialised SceneNPC."""
        scene = self._gs.current_scene
        if not scene:
            return False
        npcs = self._gs.npcs
        targets = {target.lower() for target in target_names}
        return any(
            snpc.role.lower() in targets or npcs[snpc.uuid].name.lower() in targets
            for snpc in scene.npcs_present
            if snpc.uuid and snpc.uuid in npcs
        )

    def ensure_targets_in_scene(self, target_names: list[str], *, allow_strangers: bool = True) -> None:
        """Make sure every target is represented as a SceneNPC.

        ``allow_strangers=False`` (in-scene turns, which generate no NPCs) only seats named residents.
        """
        scene = self._gs.current_scene
        if not scene:
            return
        known = {snpc.role.lower() for snpc in scene.npcs_present}
        known.update(self._gs.npcs[uid].name.lower() for uid in npc_common.initialised_scene_witnesses(self._gs))
        for target in target_names:
            if target.lower() in known:
                continue
            resident = residents.resident_named(self._gs, scene.location_id, target)
            if resident is not None:
                # Calling out to someone who lives here brings *them* in.
                scene.npcs_present.append(SceneNPC(role=target, uuid=resident.uuid))
            elif allow_strangers and not residents.is_known_name(self._gs, target):
                # A name that belongs to someone elsewhere must not spawn a stranger under it.
                scene.npcs_present.append(SceneNPC(role=target))

    async def init_scene_npcs(
        self,
        npc_generator: NPCGenerator,
        register_npc: Callable[[NPCCard], None],
        item_generator: ItemGenerator | None = None,
    ) -> list[NPCCard]:
        """Generate, equip and register a card for every SceneNPC that has none; return the new cards."""
        scene = self._gs.current_scene
        uninitialised = [snpc for snpc in scene.npcs_present if snpc.uuid is None] if scene else []
        if not uninitialised:
            return []
        cards: list[NPCCard] = await npc_generator.execute(
            input_data=[snpc.role for snpc in uninitialised],
            context={"game_state": self._gs},
        )
        if item_generator:
            await asyncio.gather(*(self._expand_inventory(card, item_generator) for card in cards))
        for scene_npc, card in zip(uninitialised, cards, strict=False):
            register_npc(card)
            scene_npc.uuid = card.uuid
        return cards

    async def _expand_inventory(self, card: NPCCard, item_generator: ItemGenerator) -> None:
        """Expand the NPC generator's initial labels into typed possessions."""
        if card.inventory:
            expanded = await item_generator.execute(
                input_data=[entry.name for entry in card.inventory],
                context={
                    "mode": "batch",
                    "game_state": self._gs,
                    "owner_context": f"{card.name}, {card.occupation}",
                },
            )
            card.inventory = inventory_entries(expanded, card.uuid)
