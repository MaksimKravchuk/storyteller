"""Wrap entity mentions in narrator HTML with clickable ``<span class="poi" data-kind data-id>`` spans.

Matches lemma sequences, not surface forms: Russian, the main play language, is heavily inflected.
Only text nodes are rewritten, never tags or attribute values.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from html import escape

from formatting.entity_lemmatizers import Lemmatizer, NounTest, pick_lemmatizer, pick_noun_test
from formatting.entity_short_forms import npc_short_forms, unambiguous_forms
from models.visible_entity import VisibleEntity

_TAG_RE = re.compile(r"(<[^>]+>)")
_TOKEN_RE = re.compile(r"\w+")


@dataclass(frozen=True)
class _AliasPlan:
    entity_id: str
    kind: str
    lemmas: tuple[str, ...]


def wrap_entities(
    html: str,
    entities: list[VisibleEntity],
    language: str,
    token_cache: dict[str, str] | None = None,
) -> str:
    """Return ``html`` with entity-alias mentions wrapped in clickable spans.

    ``html`` must come from :func:`formatting.markdown_render.to_html`: escaping there neutralises
    player-controlled content. Share one ``token_cache`` when wrapping many lines, because
    lemmatisation dominates the cost on Russian prose.
    """
    if not html or not entities:
        return html
    lemmatize = pick_lemmatizer(language)
    plans = _build_plans(entities, lemmatize, pick_noun_test(language))
    if not plans:
        return html
    lemma_cache = {} if token_cache is None else token_cache
    # Splitting on a capturing group puts the tags at odd positions.
    return "".join(
        part if index % 2 else _wrap_text(part, plans, lemmatize, lemma_cache)
        for index, part in enumerate(_TAG_RE.split(html))
    )


def _build_plans(
    entities: list[VisibleEntity],
    lemmatize: Lemmatizer,
    is_noun: NounTest | None,
) -> list[_AliasPlan]:
    """Turn every alias and every unambiguous NPC short form into a match plan, longest first."""
    plans: list[_AliasPlan] = []
    for entity in entities:
        for alias in entity.names:
            lemmas = tuple(lemmatize(token) for token in _TOKEN_RE.findall(alias))
            if lemmas:
                plans.append(_AliasPlan(entity_id=entity.id, kind=entity.kind, lemmas=lemmas))
    full_aliases = [(plan.entity_id, plan.lemmas) for plan in plans]
    short_forms = unambiguous_forms(npc_short_forms(entities, is_noun, lemmatize), full_aliases)
    plans.extend(_AliasPlan(entity_id=owner, kind="npc", lemmas=lemmas) for owner, lemmas in short_forms)
    plans.sort(key=lambda plan: len(plan.lemmas), reverse=True)
    return plans


def _wrap_text(text: str, plans: list[_AliasPlan], lemmatize: Lemmatizer, lemma_cache: dict[str, str]) -> str:
    """Wrap the longest alias found at each token of a tag-free chunk."""
    tokens = list(_TOKEN_RE.finditer(text))
    for token in tokens:
        if token.group() not in lemma_cache:
            lemma_cache[token.group()] = lemmatize(token.group())
    lemmas = tuple(lemma_cache[token.group()] for token in tokens)
    parts: list[str] = []
    cursor = 0
    for index, token in enumerate(tokens):
        if token.start() < cursor:
            continue
        plan = next((plan for plan in plans if lemmas[index : index + len(plan.lemmas)] == plan.lemmas), None)
        if plan is None:
            continue
        end = tokens[index + len(plan.lemmas) - 1].end()
        parts.append(text[cursor : token.start()])
        parts.append(
            f'<span class="poi" data-kind="{escape(plan.kind)}" data-id="{escape(plan.entity_id)}">'
            f"{text[token.start() : end]}</span>"
        )
        cursor = end
    return "".join((*parts, text[cursor:]))
