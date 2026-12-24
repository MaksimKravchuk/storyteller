"""Opportunity-window detection for NPC autonomous turns.

When an NPC shares a scene with a target of standing intent (relationship or
knowledge fact), the turn prompt gets an OPPORTUNITY clause. Hostile targets
take precedence over positive ones, so the combat path is never softened.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from typing import NamedTuple

from cast.npc.common import initialised_scene_witnesses
from cast.npc.goals import WARM_RELATIONSHIP_KINDS, has_active_tactical_goal
from knowledge.query import KnowledgeQueryEngine
from models.game_state import GameState
from models.npc_card import NPCCard
from models.relationship import RelationshipKind

_VIOLENCE_KEYWORDS: frozenset[str] = frozenset(
    (
        "kill",
        "murder",
        "harm",
        "wound",
        "атаковать",
        "вред",
        "напасть",
        "ранить",
        "убивать",
        "убийство",
        "убить",
        "убью",
        "убьет",
        "убьёт",
    )
)
# Positive-intent stems: every social GoalKind plus a few neutral helpers.
_POSITIVE_KEYWORDS: frozenset[str] = frozenset(
    (
        "help",
        "assist",
        "aid",
        "befriend",
        "court",
        "gossip",
        "trade",
        "warn",
        "ask",
        "share",
        "support",
        "дружить",
        "помогать",
        "помочь",
        "предупредить",
        "спросить",
        "торговать",
    ),
)


def _whole_word_re(words: Iterable[str]) -> re.Pattern[str]:
    """Match any of *words* as a whole token, in English and Cyrillic text ("kill" is not in "skillful")."""
    alternation = "|".join(re.escape(word) for word in words)
    return re.compile(rf"(?<![^\W\d_])(?:{alternation})(?![^\W\d_])", re.IGNORECASE)


_VIOLENCE_RE = _whole_word_re(_VIOLENCE_KEYWORDS)
_POSITIVE_RE = _whole_word_re(_POSITIVE_KEYWORDS)

_OPPORTUNITY_TEMPLATE = (
    "OPPORTUNITY: {target} — the target of your standing hostile intent — "
    "is right here, right now. Every turn you wait is a turn you let this "
    "moment slip. Decide what THIS character, in THIS mood, with THIS "
    "equipment would do: ATTACK directly, approach under STEALTH first, "
    "or IDLE only if there is a concrete obstacle (witnesses, lack of "
    "weapon, personal code) that makes acting right now impossible. "
    "Name that obstacle in your action description if you choose to wait."
)

_POSITIVE_OPPORTUNITY_TEMPLATE = (
    "OPPORTUNITY: {target} — someone you hold a standing positive bond or "
    "intent toward — is right here, right now. This is a chance to act on "
    "it in character: approach them, offer help, propose a trade, share "
    "news, or warn them of a danger — whatever THIS character, in THIS "
    "mood, would do. Pursue the connection through words and gestures, "
    "never force. IDLE only if something concrete makes reaching out "
    "impossible right now."
)

TACTICAL_HOSTILE_CLAUSE = (
    "TACTICAL CHOICE: You have a hostile goal. Pick your approach deliberately:\n"
    "  STEALTH — close in unseen; use this when your target is not watching you.\n"
    "  MOVE    — reposition to a better angle or closer range before committing.\n"
    "  ATTACK  — direct strike; use this only when you have a clear opening.\n"
    "Commit to one action. Do not hedge."
)


class OpportunityClause(NamedTuple):
    """A resolved opportunity directive; ``is_hostile`` gates the combat-only tactical clause."""

    text: str
    is_hostile: bool


def get_opportunity_clause(npc: NPCCard, game_state: GameState) -> OpportunityClause | None:
    """Return an OPPORTUNITY directive naming a co-located target (hostile first, then positive), or None."""
    peers = {
        str(uuid): game_state.npcs[uuid].name for uuid in initialised_scene_witnesses(game_state) if uuid != npc.uuid
    }
    if not peers:
        return None
    facts = KnowledgeQueryEngine(game_state.knowledge_graph).get_context_for_npc(npc).splitlines()
    related = [(rel, peers[rel.target_uuid]) for rel in npc.relationships if rel.target_uuid in peers]

    enemies = (name for rel, name in related if rel.kind is RelationshipKind.ENEMY and rel.intensity <= -2)
    hostile = next(enemies, None) or _peer_in_facts(peers.values(), facts, _VIOLENCE_RE)
    if hostile is not None:
        return OpportunityClause(_OPPORTUNITY_TEMPLATE.format(target=hostile), is_hostile=True)

    friends = (name for rel, name in related if rel.kind in WARM_RELATIONSHIP_KINDS and rel.intensity >= 2)
    positive = next(friends, None) or _peer_in_facts(peers.values(), facts, _POSITIVE_RE)
    if positive is not None:
        return OpportunityClause(_POSITIVE_OPPORTUNITY_TEMPLATE.format(target=positive), is_hostile=False)
    return None


def _peer_in_facts(names: Iterable[str], facts: list[str], keyword_re: re.Pattern[str]) -> str | None:
    """Return the first peer named in the same fact as a keyword, or None."""
    for fact in facts:
        if keyword_re.search(fact):
            for name in names:
                if name and _whole_word_re([name]).search(fact):
                    return name
    return None


def has_own_reason_to_act(npc: NPCCard, game_state: GameState) -> bool:
    """True when the NPC is hostile, mid tactical goal, or faces a target of standing intent."""
    return (
        npc.hostility_level > 0 or has_active_tactical_goal(npc) or get_opportunity_clause(npc, game_state) is not None
    )
