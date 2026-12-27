"""Shorter match forms for long NPC descriptors.

An unintroduced NPC's alias is a whole descriptive phrase ("Плечистый мужчина с обветренным лицом"),
but the prose says "плечистого мужчину" or "the man", so the full alias almost never matches.

:func:`short_forms` derives what the prose uses: the *head* of the descriptor (everything before the
first preposition, conjunction or comma), the head cut after its first noun, and that noun alone.

:func:`unambiguous_forms` keeps only forms that can mean one person; otherwise "писарь в потёртом
тулупе" would light up as the woman whose descriptor starts with "Потёртый тулуп".
"""

from __future__ import annotations

import re
from itertools import pairwise

from formatting.entity_lemmatizers import Lemmatizer, NounTest
from models.visible_entity import VisibleEntity

TokenForm = tuple[str, ...]
OwnedForm = tuple[str, TokenForm]  # (entity id, tokens or lemmas)

_TOKEN_RE = re.compile(r"\w+")

# Words that end a descriptor's head phrase: what follows them qualifies
# the head ("мужчина [с обветренным лицом]", "a man [with a scar]").
_HEAD_BREAKERS = frozenset(
    # Russian prepositions, conjunctions and relative pronouns.
    "с со в во у на из под над без за к ко от по при о об обо перед возле около "
    "и или а но что который которая которое которые чей "
    # English prepositions, conjunctions and relative pronouns.
    "with in at on from under by near beside behind of and or but who whose which that "
    "wearing holding carrying".split(),
)
_ARTICLES = frozenset(("a", "an", "the"))


def short_forms(alias: str, is_noun: NounTest | None) -> list[TokenForm]:
    """Return shorter token sequences an alias may appear as in prose, longest first, without the full alias."""
    head = _head_tokens(alias)
    # Without a noun test the head is assumed to end in its noun (English word order).
    if is_noun is None:
        noun_idx = len(head) - 1
    else:
        noun_idx = next((index for index, token in enumerate(head) if is_noun(token)), -1)
    if noun_idx < 0:
        return []
    candidates = (tuple(head), tuple(head[: noun_idx + 1]), (head[noun_idx],))
    full = tuple(_TOKEN_RE.findall(alias))
    # The identifying head may include a name ("буфетчица Анна Петровна").
    # Later qualifiers can name places or employers ("женщина из Нижнего Новгорода").
    # Only use the words already in the visible vocabulary, subject to the same ambiguity check.
    names = [(a, b) for a, b in pairwise(head) if a.istitle() and b.istitle()]
    return [form for form in dict.fromkeys((*candidates, *names)) if form != full]


def npc_short_forms(
    entities: list[VisibleEntity],
    is_noun: NounTest | None,
    lemmatize: Lemmatizer,
) -> list[OwnedForm]:
    """Return ``(entity_id, lemmas)`` for every short form of every NPC alias."""
    return [
        (entity.id, tuple(map(lemmatize, form)))
        for entity in entities
        if entity.kind == "npc"
        for alias in entity.names
        for form in short_forms(alias, is_noun)
    ]


def _head_tokens(alias: str) -> list[str]:
    """Return the alias's leading tokens up to the first head-breaking word."""
    first_clause = alias.split(",", 1)[0]
    head: list[str] = []
    for token in _TOKEN_RE.findall(first_clause):
        if token.lower() in _HEAD_BREAKERS:
            break
        head.append(token)
    while head and head[0].lower() in _ARTICLES:
        head.pop(0)
    return head


def unambiguous_forms(owned: list[OwnedForm], full_aliases: list[OwnedForm]) -> list[OwnedForm]:
    """Keep the forms owned by one entity alone and found in no other entity's full alias."""
    owners: dict[TokenForm, set[str]] = {}
    for entity_id, form in owned:
        owners.setdefault(form, set()).add(entity_id)
    kept: list[OwnedForm] = []
    for form, (owner, *others) in owners.items():
        inside_other_alias = any(_contains_run(alias, form) for entity_id, alias in full_aliases if entity_id != owner)
        if not others and not inside_other_alias:
            kept.append((owner, form))
    return kept


def _contains_run(haystack: TokenForm, needle: TokenForm) -> bool:
    """Return whether ``needle`` occurs as a contiguous run inside ``haystack``."""
    width = len(needle)
    return any(haystack[start : start + width] == needle for start in range(len(haystack) - width + 1))
