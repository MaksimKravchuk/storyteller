"""Transcript rendering helpers for the web interface."""

from __future__ import annotations

from html import escape
from typing import Any

from loguru import logger
from pydantic import JsonValue, ValidationError

from formatting import markdown_render
from formatting.entity_markup import wrap_entities
from interfaces.web.schemas import TurnEntry
from models.visible_entity import VisibleEntity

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
        player_text = str(entry.get("player_action") or "")
        if player_text:
            transcript.append(TurnEntry(role="player", text=player_text, html=render_player_html(player_text)))
        narrator_text = str(entry.get("response") or "")
        if narrator_text:
            entities = _rehydrate_entities(entry.get("visible_entities"))
            html = render_narrator_html(narrator_text, entities, language, token_cache)
            transcript.append(TurnEntry(role="narrator", text=narrator_text, html=html))
    return transcript


def _rehydrate_entities(raw: JsonValue) -> list[VisibleEntity]:
    """Rebuild ``VisibleEntity`` instances from a persisted log entry, skipping malformed payloads."""
    if not isinstance(raw, list):
        return []
    rehydrated: list[VisibleEntity] = []
    errors: list[ValidationError] = []
    for payload in raw:
        try:
            rehydrated.append(VisibleEntity.model_validate(payload))
        except ValidationError as exc:
            errors.append(exc)
    if errors:
        # One representative traceback per batch: schema drift stays visible without flooding Sentry.
        logger.opt(exception=errors[0]).warning(
            "build_transcript: skipped {0} malformed visible_entity payload(s)", len(errors)
        )
    return rehydrated
