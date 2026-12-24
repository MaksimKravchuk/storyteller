"""Populate ``PlayerState.known_npcs`` from Actor ``[REVEALED: ...]`` tags and the player's own text.

Invariant: only current-scene NPCs resolve, so same-name NPCs elsewhere never leak in.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import Any
from uuid import UUID

from cast.npc.common import initialised_scene_witnesses
from models.game_state import GameState

_SELF_TOKEN = "self"


def _build_scene_name_index(game_state: GameState) -> dict[str, UUID]:
    """Map lowercase NPC name → UUID for every initialised scene NPC."""
    index: dict[str, UUID] = {}
    for npc_uuid in initialised_scene_witnesses(game_state):
        name = game_state.npcs[npc_uuid].name
        if name:
            index[name.lower()] = npc_uuid
    return index


def _resolve_single_token(
    raw_token: str,
    speaker_uuid: UUID,
    scene_uuids: set[UUID],
    name_index: dict[str, UUID],
) -> UUID | None:
    """Resolve one ``[REVEALED: ...]`` token to an NPC UUID, or ``None``."""
    token = raw_token.strip()
    if not token:
        return None
    if token.lower() == _SELF_TOKEN:
        return speaker_uuid if speaker_uuid in scene_uuids else None
    return name_index.get(token.lower())


def resolve_revealed_uuids(
    tokens: Iterable[str],
    speaker_uuid: UUID,
    game_state: GameState,
) -> set[UUID]:
    """Resolve ``[REVEALED: ...]`` tokens (``"self"`` = speaker) to current-scene NPC UUIDs; misses are dropped."""
    scene_uuids = set(initialised_scene_witnesses(game_state))
    name_index = _build_scene_name_index(game_state)
    resolved: set[UUID] = set()
    for raw_token in tokens:
        hit = _resolve_single_token(raw_token, speaker_uuid, scene_uuids, name_index)
        if hit is not None:
            resolved.add(hit)
    return resolved


def apply_revealed_reply(reply: Any, speaker_uuid: UUID, game_state: GameState) -> None:
    """Union resolved UUIDs from an Actor reply into ``known_npcs``."""
    if not reply.revealed_names:
        return
    game_state.player.known_npcs.update(
        resolve_revealed_uuids(reply.revealed_names, speaker_uuid, game_state),
    )


def scan_player_text_for_known_uuids(
    player_text: str,
    game_state: GameState,
) -> set[UUID]:
    """Return UUIDs of scene NPCs whose name appears as a whole word (case-insensitive) in *player_text*."""
    if not player_text:
        return set()
    return {
        npc_uuid
        for name, npc_uuid in _build_scene_name_index(game_state).items()
        if re.search(rf"\b{re.escape(name)}\b", player_text, re.IGNORECASE)
    }


def mark_player_text_introductions(player_text: str, game_state: GameState) -> set[UUID]:
    """Union scene NPCs named in *player_text* into ``known_npcs`` and return the newly added UUIDs."""
    matched = scan_player_text_for_known_uuids(player_text, game_state)
    known = game_state.player.known_npcs
    newly_known = matched - known
    known.update(matched)
    return newly_known
