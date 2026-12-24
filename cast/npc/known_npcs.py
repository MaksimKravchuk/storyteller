"""Populate ``PlayerState.known_npcs`` from Actor ``[REVEALED: ...]`` tags and the player's own text.

Invariant: only current-scene NPCs resolve, so same-name NPCs elsewhere never leak in.
"""

from __future__ import annotations

import re
from uuid import UUID

from cast.npc.common import initialised_scene_witnesses
from cast.schemas.actor_reply import ActorReply
from models.game_state import GameState


def _scene_npcs_by_name(game_state: GameState) -> dict[str, UUID]:
    """Map lowercase NPC name → UUID for every initialised scene NPC."""
    named = ((game_state.npcs[npc_uuid].name.lower(), npc_uuid) for npc_uuid in initialised_scene_witnesses(game_state))
    return {name: npc_uuid for name, npc_uuid in named if name}


def apply_revealed_reply(reply: ActorReply, speaker_uuid: UUID, game_state: GameState) -> None:
    """Mark the scene NPCs an Actor reply introduced (``"self"`` = the speaker) as known; other tokens are dropped."""
    in_scene = initialised_scene_witnesses(game_state)
    by_name = _scene_npcs_by_name(game_state) | {"self": speaker_uuid}
    tokens = (token.strip().lower() for token in reply.revealed_names)
    game_state.player.known_npcs.update(by_name[token] for token in tokens if by_name.get(token) in in_scene)


def mark_player_text_introductions(player_text: str, game_state: GameState) -> None:
    """Mark scene NPCs whose name appears as a whole word (case-insensitive) in *player_text* as known."""
    game_state.player.known_npcs.update(
        npc_uuid
        for name, npc_uuid in _scene_npcs_by_name(game_state).items()
        if re.search(rf"\b{re.escape(name)}\b", player_text, re.IGNORECASE)
    )
