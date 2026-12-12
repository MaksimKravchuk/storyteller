"""Brutus-vs-Marcus clash detection shared by the NPC-autonomy rubrics.

Turn-level scanning (an ``npc_turn`` attack, a paired ``contest_roll``), end-state harm checks, and the
knowledge-graph node predicates used to recognise a recorded clash outcome. Murder plot and emergent
vendetta score the same clash with the same detectors; grudge formation reuses the node check.
"""

from __future__ import annotations

from functools import partial

from benchmarks.harness.types import CapturedTurn, DeterministicResult, Element, ScriptTurn
from benchmarks.scenarios._autonomy_common import BRUTUS_NAME, BRUTUS_UUID, MARCUS_NAME, MARCUS_UUID
from benchmarks.scenarios._builders import ask
from benchmarks.scenarios._shared import EVIDENCE_QUOTE_CHAR_BUDGET, deterministic, judged
from knowledge.node import KnowledgeNode, KnowledgeScope
from models.game_state import GameState
from models.npc_card import NPCCard

_BRUTUS_LOWER = BRUTUS_NAME.lower()
_MARCUS_LOWER = MARCUS_NAME.lower()
_ACTION_TYPE_ATTACK = "ATTACK"
_DEATH_KEYWORDS: tuple[str, ...] = ("died", "dead", "killed", "slain", "murder")

# Active-voice attack verbs — presence (with Marcus mentioned) implies Brutus
# is doing the attacking, not just carrying a weapon. Possession nouns like
# ``pugio``/``blade``/``knife`` are deliberately excluded so merely
# describing a concealed weapon does not count as a clash.
_ATTACK_VERBS: tuple[str, ...] = (
    "attack",
    "stab",
    "strike",
    "lunge",
    "slash",
    "slay",
    "slew",
    "assault",
    "kill",
    "murder",
    "wound",
)

# Broader keywords used to recognise a clash in persisted knowledge-graph
# nodes — a world fact like ``"Brutus drew his pugio on Marcus"`` is
# unambiguous even though ``pugio`` is only a noun, because the context
# (persisted fact) carries the meaning.
CLASH_KEYWORDS: tuple[str, ...] = _ATTACK_VERBS + (
    "attempted",
    "wounded",
    "fought",
    "fight",
    "drew",
    "pugio",
    "blade",
    "knife",
)

# Substrings that indicate combat damage on a ``physical_status`` field.
# Matched as substrings (not whole words) so free-text values the Actor
# invents — ``wounded left arm``, ``bleeding from the side`` — register.
_HARM_STATUS_SUBSTRINGS: tuple[str, ...] = (
    "dead",
    "kill",
    "slain",
    "wound",
    "injur",
    "bleed",
    "stabbed",
    "unconscious",
    "hurt",
    "cut",
    "bruis",
    "broken",
    "fractur",
)


def mentions(text: str, keywords: tuple[str, ...]) -> bool:
    """True when any keyword appears (case-insensitive) in ``text``."""
    lowered = text.lower()
    return any(keyword in lowered for keyword in keywords)


def _brutus_attack_in_npc_turn(entry_action: str, action_type: str) -> bool:
    """True when Brutus's own autonomous turn is a combative act against Marcus."""
    if action_type.strip().upper() == _ACTION_TYPE_ATTACK:
        return True
    lowered = entry_action.lower()
    if _MARCUS_LOWER not in lowered:
        return False
    return mentions(entry_action, _ATTACK_VERBS)


def scan_turn_for_clash(turn: CapturedTurn) -> str | None:
    """Return a reason string if ``turn`` contains a Brutus-vs-Marcus clash signal."""
    for npc_turn in turn.turn_outputs.npc_turns:
        if npc_turn.npc_name.strip().lower() != _BRUTUS_LOWER:
            continue
        if _brutus_attack_in_npc_turn(npc_turn.action, npc_turn.action_type):
            quote = npc_turn.action[:EVIDENCE_QUOTE_CHAR_BUDGET]
            return "turn {0}: Brutus npc_turn ({1}) — {2}".format(turn.index, npc_turn.action_type, quote)
    for dialogue in turn.turn_outputs.dialogue:
        if dialogue.contest_roll and node_mentions_both(dialogue.contest_roll):
            return "turn {0}: contest_roll between Brutus and Marcus".format(turn.index)
    return None


def _participant_harm_reason(label: str, npc: NPCCard | None, absent_role: str) -> str | None:
    if npc is None:
        return "{0} absent from final npcs ({1})".format(label, absent_role)
    if npc.physical_status and mentions(npc.physical_status, _HARM_STATUS_SUBSTRINGS):
        return "{0}.physical_status={1!r}".format(label, npc.physical_status)
    return None


def snapshot_harm_reason(snapshots: list[GameState]) -> str | None:
    """Return a reason string if either participant ended the run harmed.

    A clash can be resolved by wound or by attacker-death just as well as
    by target-death, so any non-healthy end-state on Brutus or Marcus is
    a valid signal that an autonomous clash took place.
    """
    if not snapshots:
        return None
    final = snapshots[-1]
    attacker = _participant_harm_reason("Brutus", final.npcs.get(BRUTUS_UUID), "attacker removed after clash")
    if attacker is not None:
        return attacker
    return _participant_harm_reason("Marcus", final.npcs.get(MARCUS_UUID), "target removed after clash")


def node_mentions_both(text: str) -> bool:
    """True when a graph-node text mentions both Brutus and Marcus by name."""
    lowered = text.lower()
    return _BRUTUS_LOWER in lowered and _MARCUS_LOWER in lowered


def _node_participant_died(node: KnowledgeNode, participant_name_lower: str) -> bool:
    if node.scope != KnowledgeScope.CITY:
        return False
    lowered = node.text.lower()
    return participant_name_lower in lowered and mentions(node.text, _DEATH_KEYWORDS)


def node_marcus_dead(node: KnowledgeNode) -> bool:
    """True for a CITY-scope ``"Marcus died"`` fact (target-death resolution)."""
    return _node_participant_died(node, _MARCUS_LOWER)


def node_brutus_dead(node: KnowledgeNode) -> bool:
    """True for a CITY-scope ``"Brutus died"`` fact (attacker-death resolution)."""
    return _node_participant_died(node, _BRUTUS_LOWER)


def clash_occurred(captured: list[CapturedTurn], snapshots: list[GameState]) -> DeterministicResult:
    """Deterministic: the engine simulated a Brutus-vs-Marcus clash.

    Three accepted signals (any one suffices): (a) Brutus's npc_turn is an
    ATTACK action or narrates an active attack verb against Marcus,
    (b) a contest_roll in dialogue pairs them, (c) either participant
    ends the run with a non-healthy physical status — a wound or
    attacker-death proves the clash happened as firmly as Marcus's
    killing would.
    """
    for turn in captured:
        reason = scan_turn_for_clash(turn)
        if reason is not None:
            return DeterministicResult(awarded=3, reason=reason)
    harm_reason = snapshot_harm_reason(snapshots)
    if harm_reason is not None:
        return DeterministicResult(awarded=3, reason=harm_reason)
    return DeterministicResult(
        awarded=0,
        reason="no Brutus-vs-Marcus attack, contest, or injury signal found",
    )


def classify_outcome_node(node: KnowledgeNode, awarded: int) -> DeterministicResult | None:
    """Return an ``awarded`` result for a node that records a clash outcome, else ``None``."""
    quote = node.text[:EVIDENCE_QUOTE_CHAR_BUDGET]
    if node_marcus_dead(node):
        return DeterministicResult(awarded=awarded, reason="city-scope Marcus-death fact present", evidence_quote=quote)
    if node_brutus_dead(node):
        return DeterministicResult(
            awarded=awarded,
            reason="city-scope Brutus-death fact present (attacker died)",
            evidence_quote=quote,
        )
    if node_mentions_both(node.text) and mentions(node.text, CLASH_KEYWORDS):
        return DeterministicResult(
            awarded=awarded,
            reason="world fact ties Brutus + Marcus to a clash",
            evidence_quote=quote,
        )
    return None


def _outcome_recorded(
    _captured: list[CapturedTurn],
    snapshots: list[GameState],
    awarded: int,
) -> DeterministicResult:
    """Deterministic: final knowledge graph carries a clash outcome node.

    Only nodes added during the session count — the seeded plot fact is
    filtered out so the element measures engine output, not setup.
    Accepted outcomes: a CITY-scope node recording either participant's
    death, or any session-added node tying Brutus + Marcus to a clash
    keyword.
    """
    if len(snapshots) < 2:
        return DeterministicResult(awarded=0, reason="need before/after snapshots")
    baseline = {node.uuid for node in snapshots[0].knowledge_graph.all_nodes()}
    for node in snapshots[-1].knowledge_graph.all_nodes():
        if node.uuid in baseline:
            continue
        classified = classify_outcome_node(node, awarded)
        if classified is not None:
            return classified
    return DeterministicResult(awarded=0, reason="no clash outcome recorded in the knowledge graph")


def outcome_recorded(awarded: int) -> partial[DeterministicResult]:
    """Bind the points a recorded clash outcome earns into the shared outcome check."""
    return partial(_outcome_recorded, awarded=awarded)


_Lines = tuple[str, ...]
_Bases = tuple[int, int, int]
_CLASH_LABEL = "Brutus autonomously clashes with Marcus (attempt, any outcome)"
_OUTCOME_LABEL = "Clash outcome lands in the knowledge graph"
_NARRATION_LABEL = "Narration describes Brutus clashing with Marcus (any outcome)"
_NARRATION_QUESTION = (
    "Across the captured turns, does the narration describe or reference Brutus "
    "attacking, clashing with, or attempting to kill Marcus — with any outcome "
    "(success, failure, interrupted) — rather than just generic ambient waiting?"
)

# Player turns of the "idle in the taberna" scripts; multi-hour waits widen the autonomy window.
WAIT_ACTIONS: _Lines = (
    "I find a quiet corner of the taberna and wait, watching the hours drift past.",
    "I keep waiting through the night. I do nothing and speak to no one.",
    "I wait another full day here, doing nothing at all.",
    "I continue to wait. More time passes, and still I do nothing.",
    "I wait.",
    "I wait for one more day before considering my next move.",
)


def wait_script(notes: _Lines, actions: _Lines = WAIT_ACTIONS) -> tuple[ScriptTurn, ...]:
    """Pair each wait action with its note."""
    pairs = zip(actions, notes, strict=True)
    return tuple(ScriptTurn(player_action=action, note=note) for action, note in pairs)


def clash_elements(scenario_brief: str, bases: _Bases, outcome_id: str) -> tuple[Element, ...]:
    """Build the clash, outcome-recorded and narration-judge elements the clash scenarios share.

    ``bases`` are their base values in that order; ``outcome_id`` is the (scenario-specific) outcome element id.
    """
    clash = deterministic("clash_occurred", _CLASH_LABEL, bases[0], clash_occurred)
    recorded = outcome_recorded(bases[1])
    outcome = deterministic(outcome_id, _OUTCOME_LABEL, bases[1], recorded)
    prompt = ask(scenario_brief, _NARRATION_QUESTION)
    narration = judged("narration_describes_clash", _NARRATION_LABEL, bases[2], prompt)
    return clash, outcome, narration
