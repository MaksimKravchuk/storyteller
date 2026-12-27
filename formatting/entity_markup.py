"""Wrap entity mentions in narrator HTML with clickable ``<span class="poi" data-kind data-id>`` spans.

Matches lemma sequences, not surface forms: Russian, the main play language, is heavily inflected.
Only text nodes are rewritten, never tags or attribute values.
"""

from __future__ import annotations

import re
from collections.abc import Iterator
from dataclasses import dataclass
from html import escape

from formatting.entity_lemmatizers import Lemmatizer, NounTest, pick_lemmatizer, pick_noun_test
from formatting.entity_short_forms import npc_short_forms, unambiguous_forms
from models.visible_entity import VisibleEntity

_TAG_RE = re.compile(r"(<[^>]+>)")
_TOKEN_RE = re.compile(r"\w+")
_MAX_PLACES = 2


@dataclass(frozen=True)
class _AliasPlan:
    entity_id: str
    kind: str
    lemmas: tuple[str, ...]
    named: bool = False


@dataclass(frozen=True)
class _Mention:
    start: int
    end: int
    plan: _AliasPlan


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
    # Match only in text nodes. Retain offsets into the original escaped HTML
    # so choosing between aliases never requires parsing generated markup.
    best: dict[tuple[str, str], _Mention] = {}
    offset = 0
    for index, part in enumerate(_TAG_RE.split(html)):
        if index % 2 == 0:
            for hit in _mentions(part, plans, lemmatize, lemma_cache, offset):
                key = (hit.plan.kind, hit.plan.entity_id)
                if key not in best or (_named_person(hit, html) and not _named_person(best[key], html)):
                    best[key] = hit
        offset += len(part)
    # The closing paragraph usually contains the next options. Keep people
    # and tracked items independent of the limit on scenery.
    places = [hit for hit in best.values() if hit.plan.kind == "poi"]
    kept = [hit for hit in best.values() if hit.plan.kind != "poi"] + places[-_MAX_PLACES:]
    pieces: list[str] = []
    cursor = 0
    for hit in sorted(kept, key=lambda match: match.start):
        pieces.append(html[cursor : hit.start])
        pieces.append(
            f'<span class="poi" data-kind="{escape(hit.plan.kind)}" data-id="{escape(hit.plan.entity_id)}">'
            f"{html[hit.start : hit.end]}</span>"
        )
        cursor = hit.end
    return "".join((*pieces, html[cursor:]))


def _named_person(hit: _Mention, html: str) -> bool:
    words = html[hit.start : hit.end].split()
    return hit.plan.named or (hit.plan.kind == "npc" and len(words) > 1 and all(word.istitle() for word in words))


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
                # A capital at the start of a sentence alone cannot turn a role into a name.
                named = entity.kind == "npc" and alias.istitle() and len(lemmas) == 1
                plans.append(_AliasPlan(entity_id=entity.id, kind=entity.kind, lemmas=lemmas, named=named))
    full_aliases = [(plan.entity_id, plan.lemmas) for plan in plans]
    short_forms = unambiguous_forms(npc_short_forms(entities, is_noun, lemmatize), full_aliases)
    plans.extend(_AliasPlan(entity_id=owner, kind="npc", lemmas=lemmas) for owner, lemmas in short_forms)
    plans.sort(key=lambda plan: len(plan.lemmas), reverse=True)
    return plans


def _mentions(
    text: str, plans: list[_AliasPlan], lemmatize: Lemmatizer, lemma_cache: dict[str, str], offset: int
) -> Iterator[_Mention]:
    """Yield non-overlapping mentions, choosing the longest alias at each token."""
    tokens = list(_TOKEN_RE.finditer(text))
    for token in tokens:
        if token.group() not in lemma_cache:
            lemma_cache[token.group()] = lemmatize(token.group())
    lemmas = tuple(lemma_cache[token.group()] for token in tokens)
    cursor = 0
    for index, token in enumerate(tokens):
        if token.start() < cursor:
            continue
        plan = next((plan for plan in plans if lemmas[index : index + len(plan.lemmas)] == plan.lemmas), None)
        if plan is None:
            continue
        end = tokens[index + len(plan.lemmas) - 1].end()
        yield _Mention(offset + token.start(), offset + end, plan)
        cursor = end
