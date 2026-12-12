"""Rubric helpers shared across benchmark scenarios (NPC-spoke predicates, name matching, ``Element`` builders)."""

from __future__ import annotations

from dataclasses import dataclass

from benchmarks.harness.types import (
    KIND_DETERMINISTIC,
    KIND_EVIDENCE_LLM,
    CapturedTurn,
    DeterministicCheck,
    DeterministicResult,
    Element,
    EvidencePromptSpec,
)
from models.game_state import GameState

EVIDENCE_QUOTE_CHAR_BUDGET = 120


def deterministic(element_id: str, label: str, base_value: int, check: DeterministicCheck) -> Element:
    """Build a code-checked rubric :class:`Element`."""
    return Element(id=element_id, label=label, base_value=base_value, kind=KIND_DETERMINISTIC, check=check)


def judged(element_id: str, label: str, base_value: int, check: EvidencePromptSpec) -> Element:
    """Build a witness-panel (evidence-LLM) rubric :class:`Element`."""
    return Element(id=element_id, label=label, base_value=base_value, kind=KIND_EVIDENCE_LLM, check=check)


def npc_name_matches(npc_name: str, target: str) -> bool:
    """Return True when ``npc_name`` matches ``target``, case- and whitespace-insensitively."""
    return npc_name.strip().lower() == target.strip().lower()


@dataclass(frozen=True)
class NPCSpeaksOn:
    """Deterministic predicate: a named NPC emits a dialogue entry on ``turn_index``.

    Awards 1 point and stamps the reply's prefix as ``evidence_quote``.
    """

    npc_name: str
    turn_index: int

    def __call__(
        self,
        captured: list[CapturedTurn],
        _snapshots: list[GameState],
    ) -> DeterministicResult:
        if self.turn_index >= len(captured):
            return DeterministicResult(
                awarded=0,
                reason="turn {0} was not captured".format(self.turn_index),
            )
        dialogue = captured[self.turn_index].turn_outputs.dialogue
        entries = [entry for entry in dialogue if npc_name_matches(entry.npc_name, self.npc_name)]
        if not entries:
            return DeterministicResult(
                awarded=0,
                reason="no dialogue entry from {0} on turn {1}".format(self.npc_name, self.turn_index),
            )
        quote = entries[0].response[:EVIDENCE_QUOTE_CHAR_BUDGET]
        return DeterministicResult(
            awarded=1,
            reason="{0} replied on turn {1}".format(self.npc_name, self.turn_index),
            evidence_quote=quote,
        )
