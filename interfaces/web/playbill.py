"""Build and store the library playbill for a freshly started story, and the library cards that show it.

The playbill is a deterministic (no-LLM) projection of the post-prologue ``GameState``; cast names route through
``build_world_view`` and therefore ``NPCCard.label_for_player``.
"""

from __future__ import annotations

import re
from collections.abc import Mapping

from loguru import logger
from pydantic import ValidationError

from db.repository import GameRepository
from interfaces.web.view_schemas import GameSummary, Playbill, PlaybillCastMember
from interfaces.web.views import build_world_view
from models.game_state import GameState, PlayerState

_TAGLINE_MAX_CHARS = 160
_CAST_LIMIT = 4
_MARKUP_RE = re.compile(r"[*_`]")
# Latin-script sentences end at punctuation plus a space; Japanese full-width
# terminators end a sentence with no space after them.
_SENTENCE_END_RE = re.compile(r"(?<=[.!?…])\s|(?<=[。！？])")
# The engine's name for a player who left the name blank; not billed as the hero.
_ANONYMOUS_HERO = PlayerState.model_fields["name"].default


def tagline_from_opening(opening: str) -> str:
    """Return the opening's first sentence as plain text, clipped to poster length."""
    plain = " ".join(_MARKUP_RE.sub("", opening).split())
    first_sentence = _SENTENCE_END_RE.split(plain, maxsplit=1)[0]
    if len(first_sentence) <= _TAGLINE_MAX_CHARS:
        return first_sentence
    clipped = first_sentence[:_TAGLINE_MAX_CHARS].rsplit(" ", 1)[0]
    return f"{clipped.rstrip(',;:—– ')}…"


def build_playbill(game_state: GameState) -> Playbill:
    """Project the story's poster copy from current game state."""
    world = build_world_view(game_state)
    current = world.map.current
    setting = game_state.setting
    hero = game_state.player.name
    opening = next((str(entry["response"]) for entry in game_state.conversation_log if entry.get("response")), "")
    return Playbill(
        tagline=tagline_from_opening(opening),
        setting=setting.name,
        hero=None if hero == _ANONYMOUS_HERO else hero,
        hero_look=game_state.player.appearance,
        era=setting.time_period,
        region=setting.region,
        place=current.name if current else None,
        place_type=current.location_type if current else "generic",
        daypart=world.clock.time_of_day,
        cast=[PlaybillCastMember(label=person.label, known=person.known) for person in world.people[:_CAST_LIMIT]],
    )


async def save_playbill(repo: GameRepository, session_id: str, game_state: GameState) -> None:
    """Store the playbill for a new story."""
    await repo.web_games.posters.save_playbill(session_id, build_playbill(game_state).model_dump())


def _playbill(row: Mapping[str, object]) -> Playbill | None:
    raw_playbill = row.get("playbill")
    if not isinstance(raw_playbill, dict):
        return None
    try:
        return Playbill.model_validate(raw_playbill)
    except ValidationError:
        logger.warning("Library row {0} has an unreadable playbill; showing the plain card", row.get("game_id"))
        return None


def game_summary_from_row(row: Mapping[str, object]) -> GameSummary:
    """Build a compact library summary from a joined session/game/poster row."""
    setting = str(row.get("setting") or "Untitled setting")
    turn_count = row.get("turn_count")
    return GameSummary(
        game_id=str(row["game_id"]),
        title=str(row.get("title") or setting),
        setting=setting,
        turn_count=turn_count if isinstance(turn_count, int) else 0,
        playbill=_playbill(row),
        has_poster_image=bool(row.get("has_poster_image")),
    )
