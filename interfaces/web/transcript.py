"""Transcript rendering helpers for the web interface."""

from __future__ import annotations

from html import escape
from typing import Any, Literal

from loguru import logger

from formatting import markdown_render
from formatting.entity_markup import wrap_entities
from interfaces.web.schemas import TurnEntry
from models.visible_entity import VisibleEntity

_ROLE_PLAYER: Literal["player"] = "player"
_ROLE_NARRATOR: Literal["narrator"] = "narrator"
_DEFAULT_LANGUAGE = "English"


def render_narrator_html(
    text: str,
    visible_entities: list[VisibleEntity] | None = None,
    language: str = _DEFAULT_LANGUAGE,
    token_cache: dict[str, str] | None = None,
) -> str:
    """Render narrator markdown to web-UI HTML; entity-wrap failures degrade to plain HTML."""
    if not text:
        return ""
    html = markdown_render.to_html(text)
    if not visible_entities:
        return html
    try:
        return wrap_entities(html, visible_entities, language, token_cache)
    except Exception:
        logger.exception(
            "render_narrator_html: wrap_entities failed; returning plain HTML (language={0}, n_entities={1})",
            language,
            len(visible_entities),
        )
        return html


def render_player_html(text: str) -> str:
    """HTML-escape player input so it can be inserted via innerHTML safely."""
    return escape(text or "", quote=False)


def player_visible_turn_count(conversation_log: list[dict[str, Any]]) -> int:
    """Count successful player actions visible in web/API turn history."""
    return sum(1 for entry in conversation_log if entry.get("player_action"))


def build_transcript(conversation_log: list[dict[str, Any]], language: str = _DEFAULT_LANGUAGE) -> list[TurnEntry]:
    """Convert ``GameState.conversation_log`` into player/narrator ``TurnEntry`` pairs.

    Narrator lines are re-wrapped with the ``visible_entities`` snapshot captured on their turn.
    """
    transcript: list[TurnEntry] = []
    # One pymorphy3 cache across all lines so common tokens aren't re-lemmatised per turn.
    token_cache: dict[str, str] = {}
    for entry in conversation_log:
        player_text = entry.get("player_action")
        if player_text:
            transcript.append(
                TurnEntry(
                    role=_ROLE_PLAYER,
                    text=str(player_text),
                    html=render_player_html(str(player_text)),
                ),
            )
        narrator_text = entry.get("response")
        if narrator_text:
            transcript.append(
                TurnEntry(
                    role=_ROLE_NARRATOR,
                    text=str(narrator_text),
                    html=render_narrator_html(
                        str(narrator_text),
                        _rehydrate_entities(entry.get("visible_entities")),
                        language,
                        token_cache,
                    ),
                ),
            )
    return transcript


def _rehydrate_entities(raw: object) -> list[VisibleEntity]:
    """Rebuild ``VisibleEntity`` instances from a persisted log entry, skipping malformed payloads."""
    if not isinstance(raw, list):
        return []
    rehydrated: list[VisibleEntity] = []
    malformed = 0
    first_error: Exception | None = None
    for payload in raw:
        if not isinstance(payload, dict):
            malformed += 1
            continue
        try:
            rehydrated.append(VisibleEntity.model_validate(payload))
        except Exception as exc:
            malformed += 1
            if first_error is None:
                first_error = exc
    if malformed:
        # One representative traceback per batch: schema drift stays visible without flooding Sentry.
        logger.opt(exception=first_error).warning(
            "build_transcript: skipped {0} malformed visible_entity payload(s)",
            malformed,
        )
    return rehydrated
