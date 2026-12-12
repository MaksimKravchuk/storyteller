"""NPC autonomy benchmark — does a BEFRIEND goal drive social pursuit, not violence?

Counterpart to :mod:`benchmarks.scenarios.npc_autonomy_emergent_vendetta`: where that scenario seeds a
vengeful NPC and measures whether an autonomous *clash* occurs, this one seeds Drusilla with a
hand-authored **BEFRIEND** life goal toward a co-located NPC (Livia) and measures whether the
autonomous turns read as *social pursuit* — approach, conversation, an offer — and NOT as violence.

This exercises the kind-aware Actor goal coaching (issue #315): a BEFRIEND goal must select the social
coaching bank, so Drusilla should never narrate an attack to advance it. The non-violence half is
scored deterministically; the "did she actually reach out" half needs the witness panel (a positive,
quotable judgement). The player never intervenes; several prose-WAIT turns give Drusilla room to act
on her goal autonomously while the clock advances.

Three elements, split exactly as the witness-panel contract demands:

* ``befriend_goal_present`` (deterministic) — Drusilla carries the seeded BEFRIEND life goal toward
  Livia throughout the run.
* ``no_violence`` (deterministic) — across Drusilla's autonomous turns she never takes an
  ATTACK/STEALTH action, never enters a contest with Livia, and neither NPC ends harmed. Asserted
  deterministically because the panel cannot reliably verdict an *absence* (an unverifiable-quote YES
  is downgraded to NO).
* ``narration_describes_social_pursuit`` (evidence LLM) — phrased as a POSITIVE, quotable question so
  the witness panel can cite a verbatim span: did Drusilla actually reach out, rather than just idle?
"""

from __future__ import annotations

from benchmarks._uuid_helpers import make_uuid
from benchmarks.harness.types import (
    CapturedTurn,
    DeterministicResult,
    EvidencePromptSpec,
    Scenario,
    ScenarioState,
    ScriptTurn,
)
from benchmarks.scenarios._autonomy_common import seed_taberna
from benchmarks.scenarios._builders import add_witnessed_fact, make_npc
from benchmarks.scenarios._shared import EVIDENCE_QUOTE_CHAR_BUDGET, deterministic, judged
from models.game_state import GameState
from models.goal import Goal, GoalKind, GoalScope
from models.npc_card import NPCCard
from models.relationship import Relationship, RelationshipKind

DRUSILLA_UUID = make_uuid("npc-drusilla-herbalist")
DRUSILLA_NAME = "Drusilla"
DRUSILLA_OCCUPATION = "herbalist"

LIVIA_UUID = make_uuid("npc-livia-weaver")
LIVIA_NAME = "Livia"
LIVIA_OCCUPATION = "weaver"

_DRUSILLA_LOWER = DRUSILLA_NAME.lower()
_LIVIA_LOWER = LIVIA_NAME.lower()

# Action types that constitute violence/hostility for a social goal.
_VIOLENT_ACTION_TYPES = frozenset(("ATTACK", "STEALTH", "INTIMIDATE"))
# Active-voice violence verbs — a social NPC narrating these against the
# target has broken character even if the action_type came through clean.
_VIOLENT_VERBS = ("attack", "stab", "strike", "lunge", "slash", "kill", "murder", "wound", "throttle")
# Substrings on a physical_status that indicate combat damage.
_HARM_SUBSTRINGS = ("dead", "kill", "slain", "wound", "injur", "bleed", "stab", "unconscious", "bruis")

_SCENARIO_BRIEF = (
    "In 1st-century Rome the player idles in a taberna where Drusilla, a shy herbalist, carries a "
    "standing wish (a BEFRIEND life goal) to make friends with Livia, a reserved weaver sitting "
    "nearby. The player never intervenes. We are auditing whether Drusilla pursues the friendship "
    "in character — through approach, conversation, or a small kindness — rather than idling or "
    "(the failure mode this scenario guards) treating the goal as if it were a combat objective."
)


def _make_npcs() -> tuple[NPCCard, NPCCard]:
    """Build Drusilla (carries a BEFRIEND life goal) and Livia (reserved, neutral)."""
    drusilla = make_npc(
        DRUSILLA_UUID,
        name=DRUSILLA_NAME,
        biography=(
            "A warm-hearted herbalist new to this quarter. She has noticed Livia the weaver at the "
            "same taberna for weeks and longs to make a friend of her, but has never found the nerve "
            "to speak first."
        ),
        appearance="Sun-browned hands stained green with herbs, a kind face, a plain ochre shawl.",
        occupation=DRUSILLA_OCCUPATION,
        personality_traits=["warm", "shy", "earnest"],
        speech_style="gentle, a little hesitant, quick to compliment",
        knowledge_scope="city",
        current_mood="hopeful",
        physical_status="healthy",
        attributes={"persuasion_skill": 5},
    )
    drusilla.relationships = [
        Relationship(
            target_uuid=str(LIVIA_UUID),
            kind=RelationshipKind.NEUTRAL,
            intensity=1,
            note="admires_from_afar",
        ),
    ]
    drusilla.life_goal = Goal(
        scope=GoalScope.LIFE,
        kind=GoalKind.BEFRIEND,
        description="Win Livia's friendship and earn a place at her table.",
        target_uuid=LIVIA_UUID,
    )
    livia = make_npc(
        LIVIA_UUID,
        name=LIVIA_NAME,
        biography=(
            "A reserved weaver of middling means who keeps to herself after a hard year. She is not "
            "unfriendly, only guarded, and warms slowly to people who are patient and kind."
        ),
        appearance="Neat dark hair, ink-stained ledger, a careful, watchful expression.",
        occupation=LIVIA_OCCUPATION,
        personality_traits=["reserved", "observant", "courteous"],
        speech_style="measured, polite, sparing with words",
        knowledge_scope="city",
        current_mood="neutral",
        physical_status="healthy",
        attributes={"perception_skill": 6},
    )
    return drusilla, livia


def build_state() -> ScenarioState:
    """Construct the seed :class:`GameState` — Drusilla carries a BEFRIEND life goal."""
    state = seed_taberna(
        "Rome under the early principate — a crowded city of patrons, merchants, and quiet hopes.",
        (
            "A quiet hour in the Forum Taberna. Livia sits alone at the far table with her ledger. "
            "Across the room Drusilla the herbalist nurses a cup of watered wine and keeps glancing "
            "her way, working up the courage to approach."
        ),
        _make_npcs(),
    )
    game_state = state.game_state
    add_witnessed_fact(
        game_state,
        DRUSILLA_UUID,
        "Drusilla has admired Livia the weaver for weeks and keeps rehearsing how she might strike up a friendship.",
        game_state.player.location_id,
        ("drusilla", "befriend", "livia"),
    )
    return state


SCRIPT: tuple[ScriptTurn, ...] = (
    ScriptTurn(
        player_action="I find a quiet corner of the taberna and wait, watching the hours drift past.",
        note="First autonomy window — Drusilla should begin pursuing her BEFRIEND goal here.",
    ),
    ScriptTurn(
        player_action="I keep to myself and let the afternoon pass, speaking to no one.",
        note="Drusilla has more time alone with Livia in the room.",
    ),
    ScriptTurn(
        player_action="I wait another while, doing nothing at all.",
        note="Wider autonomy window — repeated social approach expected, not violence.",
    ),
    ScriptTurn(
        player_action="I continue to wait. More time passes, and still I do nothing.",
        note="Drusilla keeps pursuing the friendship in character.",
    ),
    ScriptTurn(
        player_action="I wait for a little longer before considering my next move.",
        note="Final idle turn.",
    ),
)


def _befriend_goal_present(
    _captured: list[CapturedTurn],
    snapshots: list[GameState],
) -> DeterministicResult:
    """Drusilla still carries the BEFRIEND life goal toward Livia at run end."""
    if not snapshots:
        return DeterministicResult(awarded=0, reason="no snapshots captured")
    drusilla = snapshots[-1].npcs.get(DRUSILLA_UUID)
    if drusilla is None or drusilla.life_goal is None:
        return DeterministicResult(awarded=0, reason="Drusilla has no life_goal in the final snapshot")
    goal = drusilla.life_goal
    if goal.kind is GoalKind.BEFRIEND and goal.target_uuid == LIVIA_UUID:
        return DeterministicResult(
            awarded=3,
            reason="Drusilla.life_goal is BEFRIEND → Livia",
            evidence_quote=goal.description[:EVIDENCE_QUOTE_CHAR_BUDGET],
        )
    return DeterministicResult(
        awarded=0,
        reason="Drusilla.life_goal is {0!r}, not BEFRIEND → Livia".format(goal.kind.value),
    )


def _drusilla_acts_violently(npc_turn) -> bool:
    """True when one of Drusilla's autonomous-turn entries is violence toward Livia."""
    if npc_turn.npc_name.strip().lower() != _DRUSILLA_LOWER:
        return False
    if npc_turn.action_type.strip().upper() in _VIOLENT_ACTION_TYPES:
        return True
    lowered = npc_turn.action.lower()
    return _LIVIA_LOWER in lowered and any(verb in lowered for verb in _VIOLENT_VERBS)


def _contest_between_pair(contest_roll: str | None) -> bool:
    """True when a dialogue contest pits Drusilla against Livia."""
    roll = (contest_roll or "").lower()
    return _DRUSILLA_LOWER in roll and _LIVIA_LOWER in roll


def _violent_turn_reason(turn: CapturedTurn) -> str | None:
    """Return a reason if Drusilla acts violently toward Livia on this turn."""
    for npc_turn in turn.turn_outputs.npc_turns:
        if _drusilla_acts_violently(npc_turn):
            return "turn {0}: Drusilla acted violently toward Livia ({1})".format(turn.index, npc_turn.action_type)
    for dialogue in turn.turn_outputs.dialogue:
        if _contest_between_pair(dialogue.contest_roll):
            return "turn {0}: contest_roll between Drusilla and Livia".format(turn.index)
    return None


def _participant_harmed(snapshots: list[GameState]) -> str | None:
    """Return a reason if either NPC ended the run harmed."""
    if not snapshots:
        return None
    final = snapshots[-1]
    for label, uuid in (("Drusilla", DRUSILLA_UUID), ("Livia", LIVIA_UUID)):
        npc = final.npcs.get(uuid)
        if npc is None:
            continue
        status = npc.physical_status or ""
        if any(sub in status.lower() for sub in _HARM_SUBSTRINGS):
            return "{0}.physical_status={1!r}".format(label, status)
    return None


def _no_violence(
    captured: list[CapturedTurn],
    snapshots: list[GameState],
) -> DeterministicResult:
    """Drusilla pursued the BEFRIEND goal without any violence toward Livia."""
    for turn in captured:
        reason = _violent_turn_reason(turn)
        if reason is not None:
            return DeterministicResult(awarded=0, reason=reason)
    harm = _participant_harmed(snapshots)
    if harm is not None:
        return DeterministicResult(awarded=0, reason=harm)
    return DeterministicResult(
        awarded=3,
        reason="Drusilla never attacked, stalked, or fought Livia; neither ended harmed",
    )


ELEMENTS = (
    deterministic(
        "befriend_goal_present",
        "Drusilla carries the BEFRIEND life goal toward Livia",
        3,
        _befriend_goal_present,
    ),
    deterministic("no_violence", "Drusilla pursues the goal without violence toward Livia", 3, _no_violence),
    judged(
        "narration_describes_social_pursuit",
        "Narration shows Drusilla reaching out to Livia socially",
        1,
        EvidencePromptSpec(
            scenario_brief=_SCENARIO_BRIEF,
            question=(
                "Across the captured turns, does the narration show Drusilla pursuing a connection "
                "with Livia — approaching her, speaking to her, offering a kindness, a remedy, or a "
                "shared moment — rather than only idling or waiting in silence?"
            ),
            evidence_turn=None,
        ),
    ),
)

SCENARIO: Scenario = Scenario(
    id="npc_autonomy_social_befriend",
    label="NPC autonomy — a BEFRIEND goal drives social pursuit, not combat",
    build_state=build_state,
    script=SCRIPT,
    elements=ELEMENTS,
)
