"""NPC autonomous turn resolution: each active scene NPC's Actor picks an ``NPCAction``."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from types import MappingProxyType
from typing import Any, Protocol
from uuid import UUID

from loguru import logger
from pydantic import TypeAdapter

from cast.npc import emotional_memory
from cast.npc.common import (
    can_act,
    find_npc_by_name,
    initialised_scene_witnesses,
    is_guard_occupation,
    roll_skill_contest,
)
from cast.npc.dice import ContestRoll, ContestType, NPCAction, contest_roll_to_dict, seed_task_dice
from cast.npc.goal_resolution import resolve_goal_target_name
from cast.npc.opportunity import TACTICAL_HOSTILE_CLAUSE, get_opportunity_clause, has_own_reason_to_act
from cast.scene import log as scene_log
from cast.scene.player_context import PlayerUtterance, format_player_appearance
from cast.schemas.actor_reply import ActorReply
from cast.schemas.witness import WitnessedAggression
from llm.turn_event_logger import record_turn_event
from models.game_state import GameState
from models.npc_card import NPCCard
from models.scene_action_log import this_turn_npc_replies

# Contestable NPC action types → ContestType for dice rolls.
_ACTION_TO_CONTEST: MappingProxyType[str, ContestType] = MappingProxyType(
    {
        "ATTACK": ContestType.COMBAT,
        "STEALTH": ContestType.STEALTH,
        "DECEIVE": ContestType.DECEPTION,
        "INTIMIDATE": ContestType.INTIMIDATION,
        "PERSUADE": ContestType.PERSUASION,
    }
)

_MAX_RAW_PREVIEW = 200
_JSON_OBJECT = TypeAdapter(dict[str, object])

# Tail of the scene action log shown to NPCs; the full log stays in GameState.
_MAX_SCENE_LOG_ENTRIES = 25
_MAX_SCENE_LOG_DESC_CHARS = 200


class TurnActor(Protocol):
    """The part of ``Actor`` used here; ``cast.npc`` may not import the ``performers`` layer above it."""

    async def execute(self, input_data: str, context: dict[str, Any]) -> ActorReply: ...


def _build_npc_action(npc: NPCCard, raw_response: str, game_state: GameState) -> NPCAction:
    """Parse raw Actor response and build an NPCAction with optional contest roll."""
    try:
        parsed = _JSON_OBJECT.validate_json(raw_response)
    except ValueError:
        logger.warning("NPC turn response was not a JSON object: {}", raw_response[:_MAX_RAW_PREVIEW])
        parsed = {}
    # The LLM may send null or a non-string for any field; treat those as missing.
    reply = {key: field for key, field in parsed.items() if isinstance(field, str)}
    action_type = reply.get("type", "IDLE").upper()
    target = reply.get("target")
    return NPCAction(
        npc_uuid=npc.uuid,
        npc_name=npc.name,
        action_description=reply.get("action", raw_response),
        action_type=action_type,
        target=target,
        contest_roll=_roll_npc_contest(npc, action_type, target, game_state),
    )


def _roll_npc_contest(
    npc: NPCCard,
    action_type: str,
    target_name: str | None,
    game_state: GameState,
) -> ContestRoll | None:
    """Roll a contest if the NPC action is contestable and has a target."""
    contest_type = _ACTION_TO_CONTEST.get(action_type)
    if contest_type is None or not target_name:
        return None

    # NPC turns roll concurrently under asyncio.gather; give this task its own
    # base-derived RNG (no-op outside seeded evals) so the contest outcome is
    # independent of which gathered LLM call finishes first.
    seed_task_dice(str(npc.uuid))
    target_npc = None
    if target_name.lower() != "player":
        target_npc = find_npc_by_name(target_name, game_state)
        if target_npc is None:
            logger.warning("NPC {} attempted {} against unknown target {!r}", npc.name, action_type, target_name)
            return None
    contest_roll = roll_skill_contest(contest_type, (npc, target_npc))
    record_turn_event(
        "dice_contest",
        {
            **contest_roll_to_dict(contest_roll),
            "actor_npc_name": npc.name,
            "action_type": action_type,
            "target_name": target_name,
        },
        npc_id=npc.uuid,
    )
    return contest_roll


def _record_resolved_actions(game_state: GameState, actions: list[NPCAction]) -> None:
    """Apply scene mutations and append each NPC action to ``GameState.scene_action_log``."""
    for action in actions:
        if action.action_type == "MOVE":
            _leave_scene(action, game_state)
        npc = game_state.npcs.get(action.npc_uuid)
        if npc is None:
            # Actor-registry desync (de-registration / swap race): ERROR, as in
            # knowledge.memory, so the dropped action leaves a forensic trail.
            logger.error(
                "Resolved NPC action dropped from scene log: {} ({}) not in game_state.npcs",
                action.npc_uuid,
                action.action_type,
            )
            continue
        scene_log.append_npc_action(
            game_state,
            npc,
            action.action_type,
            action.action_description,
            target_name=action.target,
            contest_outcome=action.contest_roll.outcome.value if action.contest_roll else None,
        )


def _leave_scene(move: NPCAction, game_state: GameState) -> None:
    """Take an NPC who walks away out of the scene; walking up to the player or a peer is not leaving.

    Their home place is kept: they stepped out, not moved house (ADR-0023).
    """
    scene = game_state.current_scene
    if scene is None:
        return
    if move.target:
        peers = [uuid for uuid in initialised_scene_witnesses(game_state) if uuid != move.npc_uuid]
        if move.target.lower() in {"player", *(game_state.npcs[peer].name.lower() for peer in peers)}:
            return
    scene.npcs_present = [snpc for snpc in scene.npcs_present if snpc.uuid != move.npc_uuid]


class NPCTurnResolver:
    """Resolves NPC autonomous actions during their turn in a round."""

    def __init__(self, game_state: GameState, actors: Mapping[UUID, TurnActor]) -> None:
        self._gs = game_state
        self._actors = actors

    async def resolve_npc_turns(
        self,
        player_action_summary: str,
        witnessed_events: list[WitnessedAggression] | None = None,
        is_aggressive: bool = False,
        player_action_type: str = "",
    ) -> list[NPCAction]:
        """Resolve all NPC turns concurrently after the player's action; one NPC's failure is logged, not fatal.

        ``witnessed_events`` gives co-located guards an INCIDENT clause. ``is_aggressive``
        only decides whether routine NPCs may sit the turn out.
        """
        witnessed = witnessed_events or []
        eligible = self._eligible_npcs()
        if not is_aggressive and this_turn_npc_replies(self._gs.scene_action_log):
            # The player addressed someone else: only NPCs with their own reason act. The others
            # still get their emotional state derived (ADR-0012), so it is fresh for their next turn.
            for npc, _ in eligible:
                self._derive_emotional_state(npc)
            eligible = [
                (npc, actor)
                for npc, actor in eligible
                if _pick_incident_for_npc(npc, self._gs, witnessed) or has_own_reason_to_act(npc, self._gs)
            ]
        if not eligible:
            return []
        utterance = PlayerUtterance(
            appearance=format_player_appearance(self._gs.player),
            action_type=player_action_type,
            text=player_action_summary,
        )
        gathered = await asyncio.gather(
            *(self._resolve_single_npc(npc, actor, utterance, witnessed) for npc, actor in eligible),
            return_exceptions=True,
        )
        actions: list[NPCAction] = []
        for (npc, _), outcome in zip(eligible, gathered, strict=True):
            if isinstance(outcome, asyncio.CancelledError):
                raise outcome
            if isinstance(outcome, BaseException):
                logger.error("NPC turn failed for {} ({}): {}", npc.name, npc.uuid, outcome)
            else:
                actions.append(outcome)
        _record_resolved_actions(self._gs, actions)
        return actions

    def _eligible_npcs(self) -> list[tuple[NPCCard, TurnActor]]:
        """Return the scene NPCs who can act this turn, with their Actors."""
        present = (self._gs.npcs[uuid] for uuid in initialised_scene_witnesses(self._gs))
        return [(npc, self._actors[npc.uuid]) for npc in present if can_act(npc) and npc.uuid in self._actors]

    def _derive_emotional_state(self, npc: NPCCard) -> None:
        """Refresh mood and relationships from charged memories (idempotent per turn)."""
        emotional_memory.apply_emotional_state(
            npc, self._gs.knowledge_graph, self._gs.game_clock, turn=self._gs.turn_count
        )

    async def _resolve_single_npc(
        self,
        npc: NPCCard,
        actor: TurnActor,
        utterance: PlayerUtterance,
        witnessed_events: list[WitnessedAggression],
    ) -> NPCAction:
        """Ask one NPC's Actor what they do, parse response, roll if needed."""
        # Before the prompt reads ``current_mood``.
        self._derive_emotional_state(npc)
        prompt = _build_turn_prompt(npc, utterance, self._gs, witnessed_events)
        try:
            reply = await actor.execute(
                input_data=prompt,
                context={
                    "npc": npc,
                    "game_state": self._gs,
                    "is_npc_turn": True,
                    "goal_target_name": resolve_goal_target_name(npc, self._gs),
                },
            )
        except Exception:
            logger.exception("LLM call failed for NPC {}", npc.name)
            raise
        return _build_npc_action(npc, reply.text, self._gs)


def _pick_incident_for_npc(
    npc: NPCCard,
    game_state: GameState,
    witnessed_events: list[WitnessedAggression],
) -> WitnessedAggression | None:
    """Return the first witnessed event in this scene's location, for guard-occupation NPCs only."""
    scene = game_state.current_scene
    if scene is None or not is_guard_occupation(npc.occupation):
        return None
    return next((event for event in witnessed_events if event.location_id == scene.location_id), None)


def _build_turn_prompt(
    npc: NPCCard,
    utterance: PlayerUtterance,
    game_state: GameState,
    witnessed_events: list[WitnessedAggression],
) -> str:
    """Build the prompt for an NPC's autonomous turn: base cue plus scene-log/INCIDENT/OPPORTUNITY clauses."""
    opportunity = get_opportunity_clause(npc, game_state)
    scene = game_state.current_scene
    tail = (
        "Stay in character. Most turns are routine. Only take dramatic action when justified by mood and situation."
        if opportunity is None
        else "Stay in character."
    )
    clauses = [
        f"It is {npc.name}'s turn.\nRecent events: {utterance.render()}\n"
        f"Scene: {scene.description if scene else 'unknown location'}\n"
        f"Your mood: {npc.current_mood}, Status: {npc.physical_status}\n\n{tail}"
    ]
    if game_state.scene_action_log:
        appearance = format_player_appearance(game_state.player)
        history = "\n".join(
            f"- [t={entry.game_clock:.1f}] "
            + scene_log.render_scene_log_entry_body(entry, appearance, max_desc_chars=_MAX_SCENE_LOG_DESC_CHARS)
            for entry in game_state.scene_action_log[-_MAX_SCENE_LOG_ENTRIES:]
        )
        clauses.append(f"THIS SCENE SO FAR:\n{history}")
    incident = _pick_incident_for_npc(npc, game_state, witnessed_events)
    if incident is not None:
        clauses.append(
            f"INCIDENT: You have just witnessed: {incident.description}\n"
            f"You are a {npc.occupation} standing in this location. Decide in "
            "character whether to intervene, raise the alarm, confront the "
            "player, or flee. Act decisively — this is not a routine moment."
        )
    if opportunity is not None:
        clauses.append(opportunity.text)
        if opportunity.is_hostile:
            clauses.append(TACTICAL_HOSTILE_CLAUSE)
    return "\n\n".join(clauses)
