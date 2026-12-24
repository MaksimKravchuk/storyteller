"""Dialogue routing helpers for Director."""

from __future__ import annotations

import asyncio
from typing import Any
from uuid import UUID

from cast.director import dialogue_helpers as dlg_helpers
from cast.director import witness as director_witness
from cast.npc import common as npc_common
from cast.npc import dice, emotional_memory
from cast.performers import anachronism
from cast.scene import log as scene_log
from cast.scene import residents as place_residents
from knowledge import charge as charge_presets
from knowledge import memory_slots as slots_mod
from knowledge import salience as salience_presets
from knowledge.memory import DialoguePair, MemoryManager
from models.game_state import GameState

_KEY_GAME_STATE = "game_state"

DialogueEntry = dict[str, str]
DialogueResult = tuple[list[DialogueEntry], set[UUID]]


def _snpc_matches(snpc: Any, targets_lower: set[str], game_state: GameState) -> bool:
    """Check whether a single SceneNPC matches any of the target names."""
    if snpc.uuid is None or snpc.uuid not in game_state.npcs:
        return False
    npc = game_state.npcs[snpc.uuid]
    return snpc.role.lower() in targets_lower or npc.name.lower() in targets_lower


def _known_scene_identifiers(scene: Any, game_state: GameState) -> set[str]:
    """Return lowercase roles and names of NPCs already in the scene."""
    npcs = game_state.npcs
    known = {snpc.role.lower() for snpc in scene.npcs_present}
    for snpc in scene.npcs_present:
        if snpc.uuid and snpc.uuid in npcs:
            known.add(npcs[snpc.uuid].name.lower())
    return known


def _seat_for_target(game_state: GameState, scene: Any, target: str, allow_strangers: bool) -> Any:
    """Return the SceneNPC a named target brings in, or ``None``.

    Calling out to someone who lives here brings *them* in. A name that
    belongs to someone elsewhere must not spawn a stranger under it.
    """
    from models.scene import SceneNPC

    resident = place_residents.resident_named(game_state, scene.location_id, target)
    if resident is not None:
        return SceneNPC(role=target, uuid=resident.uuid)
    if allow_strangers and not place_residents.is_known_name(game_state, target):
        return SceneNPC(role=target)
    return None


async def _execute_npc_dialogue(
    npc: Any,
    actor: Any,
    action_text: str,
    contest_roll: dice.ContestRoll | None,
    game_state: GameState,
) -> dict[str, str]:
    """Execute a single NPC dialogue and return the result entry."""
    # Derive mood from emotional memory before the Actor renders, so the prompt and retaliation see it.
    emotional_memory.apply_emotional_state(
        npc,
        game_state.knowledge_graph,
        game_state.game_clock,
        turn=game_state.turn_count,
    )
    prompt = [f"Player is addressing you, {npc.name}."]
    if game_state.player.appearance:
        prompt.append(f"Player appearance: {game_state.player.appearance}")
    prompt.append(f"Player action: {action_text}")
    result_entry = await dlg_helpers.actor_reply_entry(actor, npc, "\n".join(prompt), game_state)
    if contest_roll:
        actor_total = f"{contest_roll.actor_roll}+{contest_roll.actor_bonus}"
        target_total = f"{contest_roll.target_roll}+{contest_roll.target_bonus}"
        outcome = contest_roll.outcome.value
        result_entry["contest_roll"] = f"d20: actor {actor_total} vs target {target_total} → {outcome}"
    return result_entry


async def _expand_single_inventory(card: Any, item_generator: Any, game_state: GameState) -> None:
    """Expand one NPC's bare inventory strings via the ItemGenerator."""
    if not card.inventory:
        return
    owner_ctx = f"{card.name}, {card.occupation}"
    card.inventory = await item_generator.execute(
        input_data=card.inventory,
        context={
            "mode": "batch",
            _KEY_GAME_STATE: game_state,
            "owner_context": owner_ctx,
        },
    )


async def _expand_npc_inventories(
    new_cards: list[Any],
    item_generator: Any,
    game_state: GameState,
) -> None:
    """Use the ItemGenerator to upgrade bare inventory strings on new NPCs."""
    await asyncio.gather(*(_expand_single_inventory(card, item_generator, game_state) for card in new_cards))


def _record_dialogue_in_scene_log(
    game_state: GameState,
    work_items: list[tuple[Any, Any, str, dice.ContestRoll | None]],
    dialogue_entries: list[DialogueEntry],
) -> None:
    """Append each NPC's dialogue reply to ``GameState.scene_action_log``."""
    for work_item, entry in zip(work_items, dialogue_entries, strict=True):
        scene_log.append_npc_dialogue(game_state, work_item[0], entry.get("response", ""))


class DialogueHandler:
    """Routes dialogue to Actor agents and manages scene NPCs."""

    def __init__(
        self,
        game_state: GameState,
        actors: dict[UUID, Any],
        memory_manager: MemoryManager,
    ) -> None:
        self._gs = game_state
        self._actors = actors
        self._memory_manager = memory_manager

    async def handle_dialogue(
        self,
        player_action: str,
        target_names: list[str],
        is_aggressive: bool = False,
        contest_info: dict[str, Any] | None = None,
        anachronism_assessment: anachronism.AnachronismAssessment | None = None,
    ) -> DialogueResult:
        """Route dialogue to the targeted Actors and persist the resulting memories.

        Targeted NPCs get an LLM-summarised memory; co-witnesses get a verbatim
        overheard transcript at no LLM cost. All writes finish before returning so
        the next Actor call can read them. Returns ``(entries, combat_engaged_uuids)``;
        the latter skip a redundant retaliation prompt because their combat dice
        already resolved the aggression. ``anachronism_assessment`` comes precomputed from Decide.
        """
        assessment = anachronism_assessment
        player_action = anachronism.perceived_action(assessment, player_action)
        work_items = self._collect_targets(target_names, player_action, is_aggressive, contest_info)
        dialogue_entries = list(
            await asyncio.gather(*(_execute_npc_dialogue(*wi, self._gs) for wi in work_items)),
        )
        dlg_helpers.append_conversation_history(work_items, dialogue_entries, player_action)
        _record_dialogue_in_scene_log(self._gs, work_items, dialogue_entries)
        scene = self._gs.current_scene
        await self._memory_manager.summarize_interactions_batch(
            dlg_helpers.format_dialogue_summary_pairs(
                work_items,
                dialogue_entries,
                player_action,
                player_name=self._gs.player.name,
            ),
            self._gs.game_clock,
            location_id=scene.location_id if scene else None,
            subject_id=self._gs.player.uuid,
        )
        director_witness.record_anachronism_encounter(
            self._memory_manager,
            self._gs,
            assessment,
            player_action,
            [work_item[0].uuid for work_item in work_items],
        )
        director_witness.broadcast_cowitness_memories(
            work_items,
            dialogue_entries,
            player_action,
            self._gs,
            self._memory_manager,
        )
        return dialogue_entries, {
            work_item[0].uuid
            for work_item in work_items
            if work_item[3] is not None and work_item[3].contest_type == dice.ContestType.COMBAT
        }

    def targets_match_scene_npcs(self, target_names: list[str]) -> bool:
        """Return True if any target name matches an initialised SceneNPC."""
        scene = self._gs.current_scene
        if not scene or not target_names:
            return False
        targets_lower = {target.lower() for target in target_names}
        return any(_snpc_matches(snpc, targets_lower, self._gs) for snpc in scene.npcs_present)

    def ensure_targets_in_scene(self, target_names: list[str], *, allow_strangers: bool = True) -> None:
        """Make sure every target is represented as a SceneNPC.

        ``allow_strangers=False`` (in-scene turns, which generate no NPCs) only seats named residents.
        """
        scene = self._gs.current_scene
        if not scene:
            return
        known = _known_scene_identifiers(scene, self._gs)
        for target in target_names:
            if target.lower() in known:
                continue
            seat = _seat_for_target(self._gs, scene, target, allow_strangers)
            if seat is not None:
                scene.npcs_present.append(seat)

    async def init_scene_npcs(
        self,
        npc_generator: Any,
        register_fn: Any,
        item_generator: Any | None = None,
    ) -> list[Any]:
        """Initialise any SceneNPC objects that need full NPCCard + Actor."""
        scene = self._gs.current_scene
        if not scene:
            return []
        uninit = [snpc for snpc in scene.npcs_present if snpc.uuid is None]
        if not uninit:
            return []
        new_cards = await npc_generator.execute(
            input_data=[snpc.role for snpc in uninit],
            context={_KEY_GAME_STATE: self._gs},
        )

        if item_generator:
            await _expand_npc_inventories(new_cards, item_generator, self._gs)

        for scene_npc, card in zip(uninit, new_cards, strict=False):
            register_fn(card)
            scene_npc.uuid = card.uuid
        return list(new_cards)

    async def summarize_retaliations(
        self,
        retaliation_entries: list[dict[str, Any]],
        player_action: str,
    ) -> None:
        """Persist a WITNESSED memory node for each retaliating NPC.

        Keyed on ``npc_uuid`` so ``get_memories_held_by(retaliator)`` finds the
        fight; the ``[retaliation]`` prefix separates provoked from targeted combat.
        """
        player_name = self._gs.player.name
        pairs: list[DialoguePair] = [
            (
                entry["npc_uuid"],
                "[retaliation] Player: {}\n{}: {}".format(
                    player_action,
                    entry.get("npc_name", ""),
                    entry.get("response", ""),
                ),
                slots_mod.MemorySlots(
                    subject=entry.get("npc_name", "") or None,
                    object=player_name,
                    action="retaliated_against",
                ),
                # Felt charge so the retaliator builds a grudge; otherwise the memory is emotionally inert.
                charge_presets.RETALIATION,
            )
            for entry in retaliation_entries
            if entry.get("npc_uuid")
        ]
        scene = self._gs.current_scene
        await self._memory_manager.summarize_interactions_batch(
            pairs,
            self._gs.game_clock,
            location_id=scene.location_id if scene else None,
            salience=salience_presets.RETALIATION,
            subject_id=self._gs.player.uuid,
        )

    def _collect_targets(
        self,
        target_names: list[str],
        player_action: str,
        is_aggressive: bool,
        contest_info: dict[str, Any] | None = None,
    ) -> list[tuple[Any, Any, str, dice.ContestRoll | None]]:
        """Match target names to NPCs and prepare dialogue work items."""
        matched_uuids = npc_common.resolve_target_uuids(target_names, self._gs)
        return [
            (
                self._gs.npcs[uid],
                self._actors[uid],
                *dlg_helpers.build_contested_action(
                    player_action,
                    self._gs.npcs[uid],
                    is_aggressive,
                    contest_info,
                ),
            )
            for uid in matched_uuids
            if uid in self._actors
        ]
