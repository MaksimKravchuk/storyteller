"""Opportunity-window detection for NPC autonomous turns.

When an NPC shares a scene with someone they have a standing intent
toward, the autonomous-turn prompt lifts the baseline "most turns are
routine" nudge and appends an OPPORTUNITY clause so the LLM can choose
in character whether to act on the moment. Two flavours are detected:

* a *hostile* opportunity — a hostile :class:`~models.relationship.Relationship`
  or a violence-flavoured knowledge fact naming the co-located NPC — which
  also appends the combat-only :data:`TACTICAL_HOSTILE_CLAUSE`;
* a *positive* opportunity — a FRIEND/ALLY/KIN relationship or a
  help/trade/warn-flavoured knowledge fact — which invites a non-violent
  social action and never carries the combat coaching.

Hostile wins precedence: when both could fire, the hostile clause is
returned unchanged so the combat path is never softened. Routine NPCs
(neutral relationships, neutral knowledge) fall through every gate here
and see the unchanged baseline prompt.

:func:`has_own_reason_to_act` gates who keeps an autonomous turn when the
player addressed someone on a non-aggressive turn: only NPCs that are
hostile, mid tactical goal, or facing a target of standing intent.
"""

from __future__ import annotations

import re
from typing import Callable, NamedTuple
from uuid import UUID

from knowledge.query import KnowledgeQueryEngine
from models.game_state import GameState
from models.goal import GoalStatus
from models.npc_card import NPCCard
from models.relationship import Relationship, RelationshipKind
from models.scene import Scene

KNOWLEDGE_VIOLENCE_KEYWORDS: frozenset[str] = frozenset(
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
# Positive-intent stems. Cover every social GoalKind the generator and
# Chronicler can advertise (befriend, court, gossip, trade, help, warn,
# ask) plus a few neutral helpers (assist, aid, share, support) so a
# knowledge fact phrased around any of them can surface an opportunity.
KNOWLEDGE_POSITIVE_KEYWORDS: frozenset[str] = frozenset(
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
POSITIVE_RELATIONSHIP_KINDS: frozenset[RelationshipKind] = frozenset(
    (RelationshipKind.FRIEND, RelationshipKind.ALLY, RelationshipKind.KIN),
)

# A relationship→target-name resolver: applies a kind/intensity gate then
# resolves the co-located target's display name (or None).
TargetResolver = Callable[[Relationship, "set[str]", GameState], "str | None"]


def _keyword_regex(keywords: frozenset[str]) -> re.Pattern[str]:
    """Compile a Unicode-aware token alternation for whole-token keywords.

    The negative letter guards stop substring false positives in English and
    Cyrillic text (e.g. "kill" inside "skillful", "aid" inside "maiden").
    """
    ordered_keywords = sorted(keywords, key=len, reverse=True)
    escaped_keywords = [re.escape(keyword) for keyword in ordered_keywords]
    alternation = "|".join(escaped_keywords)
    return re.compile(
        rf"(?<![^\W\d_])(?:{alternation})(?![^\W\d_])",
        re.IGNORECASE,
    )


KNOWLEDGE_KEYWORD_RE = _keyword_regex(KNOWLEDGE_VIOLENCE_KEYWORDS)
POSITIVE_KEYWORD_RE = _keyword_regex(KNOWLEDGE_POSITIVE_KEYWORDS)


def co_located_npc_uuids(scene: Scene, self_npc: NPCCard) -> list[UUID]:
    """Return the UUIDs of every other NPC sharing ``scene`` with ``self_npc``."""
    uuids: list[UUID] = []
    for snpc in scene.npcs_present:
        if snpc.uuid is not None and snpc.uuid != self_npc.uuid:
            uuids.append(snpc.uuid)
    return uuids


def resolve_named_target(rel: Relationship, co_located_set: set[str], game_state: GameState) -> str | None:
    """Resolve a relationship's target NPC display name when co-located, else None.

    Shared tail of the hostile and positive resolvers — the caller applies
    the kind/intensity gate before this runs. The ``UUID`` parse is guarded
    so a malformed/legacy ``target_uuid`` cannot crash the sync turn path.
    """
    if rel.target_uuid not in co_located_set:
        return None
    try:
        npc_uuid = UUID(rel.target_uuid)
    except ValueError:
        return None
    target_npc = game_state.npcs.get(npc_uuid)
    return target_npc.name if target_npc else None


def name_from_knowledge(
    npc: NPCCard,
    co_located_uuids: list[UUID],
    game_state: GameState,
    keyword_re: re.Pattern[str],
) -> str | None:
    """Return a co-located NPC named in a ``keyword_re``-matching knowledge fact, or None."""
    co_located_names = _co_located_display_names(co_located_uuids, game_state)
    if not co_located_names:
        return None
    query_engine = KnowledgeQueryEngine(game_state.knowledge_graph)
    knowledge_text = query_engine.get_context_for_npc(npc)
    if not knowledge_text:
        return None
    for fact_text in knowledge_text.splitlines():
        if keyword_re.search(fact_text):
            name = _names_in_text(co_located_names, fact_text)
            if name is not None:
                return name
    return None


def _names_in_text(names: list[str], text: str) -> str | None:
    """Return the first name from *names* that appears as a full token in *text*, or None."""
    for candidate in names:
        if not candidate:
            continue
        pattern = rf"(?<![^\W\d_])(?:{re.escape(candidate)})(?![^\W\d_])"
        if re.search(pattern, text, re.IGNORECASE):
            return candidate
    return None


def _co_located_display_names(co_located_uuids: list[UUID], game_state: GameState) -> list[str]:
    """Resolve UUIDs to NPC display names, skipping any not registered in game state."""
    names: list[str] = []
    for uuid in co_located_uuids:
        npc = game_state.npcs.get(uuid)
        if npc is not None:
            names.append(npc.name)
    return names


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
    """A resolved opportunity directive plus whether it is hostile.

    ``is_hostile`` gates the combat-only :data:`TACTICAL_HOSTILE_CLAUSE`
    follow-up in the turn prompt — a positive (ally) opportunity must not
    inherit the STEALTH/ATTACK coaching.
    """

    text: str
    is_hostile: bool


def get_opportunity_clause(npc: NPCCard, game_state: GameState) -> OpportunityClause | None:
    """Return an OPPORTUNITY directive naming a co-located target, or None.

    A hostile co-located target (relationship or violent knowledge fact)
    yields a hostile clause and takes precedence. Failing that, a positive
    co-located target (FRIEND/ALLY/KIN relationship or positive-intent
    knowledge fact) yields a non-violent clause. Returns ``None`` when no
    gate fires (routine turn).
    """
    scene = game_state.current_scene
    if scene is None:
        return None
    co_located = co_located_npc_uuids(scene, npc)
    if not co_located:
        return None
    hostile = _name_from_relationship(npc, co_located, game_state, _resolve_hostile_target) or name_from_knowledge(
        npc, co_located, game_state, KNOWLEDGE_KEYWORD_RE
    )
    if hostile is not None:
        return OpportunityClause(_OPPORTUNITY_TEMPLATE.format(target=hostile), is_hostile=True)
    positive = _name_from_relationship(npc, co_located, game_state, _resolve_positive_target) or name_from_knowledge(
        npc, co_located, game_state, POSITIVE_KEYWORD_RE
    )
    if positive is not None:
        return OpportunityClause(_POSITIVE_OPPORTUNITY_TEMPLATE.format(target=positive), is_hostile=False)
    return None


def _resolve_hostile_target(rel: Relationship, co_located_set: set[str], game_state: GameState) -> str | None:
    if rel.kind != RelationshipKind.ENEMY or rel.intensity > -2:
        return None
    return resolve_named_target(rel, co_located_set, game_state)


def _resolve_positive_target(rel: Relationship, co_located_set: set[str], game_state: GameState) -> str | None:
    if rel.kind not in POSITIVE_RELATIONSHIP_KINDS or rel.intensity < 2:
        return None
    return resolve_named_target(rel, co_located_set, game_state)


def _name_from_relationship(
    npc: NPCCard,
    co_located_uuids: list[UUID],
    game_state: GameState,
    resolve: TargetResolver,
) -> str | None:
    co_located_set = {str(uid) for uid in co_located_uuids}
    for rel in npc.relationships:
        name = resolve(rel, co_located_set, game_state)
        if name is not None:
            return name
    return None


def has_own_reason_to_act(npc: NPCCard, game_state: GameState) -> bool:
    """True when the NPC is hostile, mid tactical goal, or faces a target of standing intent."""
    if npc.hostility_level > 0 or _in_tactical_goal(npc):
        return True
    return get_opportunity_clause(npc, game_state) is not None


def _in_tactical_goal(npc: NPCCard) -> bool:
    tactical = npc.tactical_goal
    return tactical is not None and tactical.status is GoalStatus.ACTIVE
