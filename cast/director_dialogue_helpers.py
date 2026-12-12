"""Pure helper functions for dialogue routing."""

from __future__ import annotations

import random
from typing import Any
from uuid import UUID

from loguru import logger

from cast import dice as dice_mod, director_context, known_npcs
from cast.dice import (
    ContestOutcome,
    ContestRoll,
    ContestType,
    roll_contest,
)
from knowledge.memory import DialoguePair
from knowledge.memory_slots import MemorySlots
from llm.turn_event_logger import record_turn_event
from models.game_state import GameState


def role_matched_uuids(targets_lower: set[str], game_state: GameState) -> set[UUID]:
    """Return UUIDs of scene NPCs whose role matches a target name."""
    scene = game_state.current_scene
    if not scene:
        return set()
    matched: set[UUID] = set()
    for snpc in scene.npcs_present:
        if snpc.uuid is not None and snpc.role.lower() in targets_lower:
            matched.add(snpc.uuid)
    return matched


def name_matched_uuids(targets_lower: set[str], game_state: GameState) -> set[UUID]:
    """Return UUIDs of NPCs whose name matches a target."""
    matched: set[UUID] = set()
    for uid, npc in game_state.npcs.items():
        if npc.name.lower() in targets_lower:
            matched.add(uid)
    return matched


def deduplicate_by_name(uuids: set[UUID], game_state: GameState) -> list[UUID]:
    """De-duplicate NPC UUIDs so each name appears only once."""
    seen: set[str] = set()
    unique_uuids: list[UUID] = []
    for uid in uuids:
        npc = game_state.npcs.get(uid)
        if npc and npc.name.lower() not in seen:
            seen.add(npc.name.lower())
            unique_uuids.append(uid)
    return unique_uuids


def resolve_target_uuids(target_names: list[str], game_state: GameState) -> list[UUID]:
    """Resolve target names to a de-duplicated list of NPC UUIDs."""
    targets_lower = {target.lower() for target in target_names}
    matched = role_matched_uuids(targets_lower, game_state) | name_matched_uuids(targets_lower, game_state)
    return deduplicate_by_name(matched, game_state)


def _format_contest_text(
    player_action: str,
    contest_roll: ContestRoll,
    status_hint: str = "",
) -> str:
    """Format action text with dice roll result for prompt injection."""
    return (
        "{0}\n\n"
        "[DICE ROLL: actor {1}+{2} vs "
        "target {3}+{4}]\n"
        "OUTCOME: {5}\n"
        "You MUST narrate this outcome. Do NOT override the dice result.{6}"
    ).format(
        player_action,
        contest_roll.actor_roll,
        contest_roll.actor_bonus,
        contest_roll.target_roll,
        contest_roll.target_bonus,
        contest_roll.description,
        status_hint,
    )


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
    npc: Any,
    is_aggressive: bool = False,
    contest_info: dict | None = None,
    _rng: random.Random | None = None,
) -> tuple[str, ContestRoll | None]:
    """Build action text and optional contest roll for an NPC interaction.

    If *is_aggressive* is True, a combat contest is rolled (takes priority).
    If *contest_info* is provided (``{"type": "...", "target": "..."}``),
    a contest of the specified type is rolled.
    Otherwise, plain text is returned with no roll.
    """
    if is_aggressive:
        return _roll_and_format(player_action, npc, ContestType.COMBAT, default_skill=3, _rng=_rng)

    if contest_info:
        try:
            ctype = ContestType(contest_info.get("type", "combat"))
        except ValueError:
            logger.warning("Unknown contest type {!r}, falling back to COMBAT", contest_info.get("type"))
            ctype = ContestType.COMBAT
        return _roll_and_format(player_action, npc, ctype, default_skill=0, _rng=_rng)

    return player_action, None


def _roll_and_format(
    player_action: str,
    npc: Any,
    contest_type: ContestType,
    default_skill: int = 0,
    _rng: random.Random | None = None,
) -> tuple[str, ContestRoll]:
    """Roll a contest and format the action text with the result."""
    _actor_attr, target_attr = dice_mod.CONTEST_SKILL_MAP[contest_type]
    contest_roll = roll_contest(contest_type, 0, npc.get_attribute(target_attr, default_skill), _rng=_rng)
    status_hint = combat_status_hint(contest_roll.outcome) if contest_type == ContestType.COMBAT else ""
    record_turn_event(
        "dice_contest",
        {
            **dice_mod.contest_roll_to_dict(contest_roll),
            "player_action": player_action,
            "npc_name": getattr(npc, "name", None),
        },
        npc_id=getattr(npc, "uuid", None),
    )
    return _format_contest_text(player_action, contest_roll, status_hint), contest_roll


async def actor_reply_entry(actor: Any, npc: Any, input_data: str, game_state: GameState) -> dict[str, Any]:
    """Run one Actor call for *npc*, apply its ``[REVEALED:]`` names, and build the result entry.

    Shared by dialogue and retaliation; ``npc_uuid`` feeds the Narrator's
    known-name gate and pins retaliation memories to the speaker.
    """
    reply = await actor.execute(
        input_data=input_data,
        context={
            "npc": npc,
            "game_state": game_state,
            "location_name": director_context.get_location_name(npc.location_id, game_state),
        },
    )
    known_npcs.apply_revealed_reply(reply, npc.uuid, game_state)
    return {"npc_uuid": npc.uuid, "npc_name": npc.name, "response": reply.text}


def format_dialogue_summary_pairs(
    work_items: list[tuple[Any, Any, str, ContestRoll | None]],
    dialogue_entries: list[dict[str, str]],
    player_action: str,
    player_name: str,
) -> list[DialoguePair]:
    """Build ``(npc_id, log, slots)`` :data:`DialoguePair`s for the memory summariser.

    Each pair carries the NPC id, the raw transcript, and structured
    slots (subject = NPC name, object = player name, action = ``said``).
    The slots are deterministic from the speaker/listener pair so the
    memory summariser only needs to generate the free-text summary.
    """
    return [
        (
            work_item[0].uuid,
            "Player: {0}\n{1}: {2}".format(
                player_action,
                work_item[0].name,
                entry.get("response", ""),
            ),
            MemorySlots(subject=work_item[0].name, object=player_name, action="said"),
        )
        for work_item, entry in zip(work_items, dialogue_entries)
    ]


_ROLE_USER = "user"
_ROLE_ASSISTANT = "assistant"


def append_conversation_history(
    work_items: list[tuple[Any, Any, str, ContestRoll | None]],
    dialogue_entries: list[dict[str, str]],
    player_action: str,
) -> None:
    """Append the bare player utterance + NPC reply to each NPC's persisted log.

    Bare ``player_action`` is used (not the contest-wrapped ``action_text``
    seen by the Actor LLM) so the persisted history matches the
    role/content shape the benchmark fixture and the JSONB column expect.
    """
    for work_item, entry in zip(work_items, dialogue_entries):
        npc = work_item[0]
        npc.conversation_history.append({"role": _ROLE_USER, "content": player_action})
        npc.conversation_history.append({"role": _ROLE_ASSISTANT, "content": entry.get("response", "")})
