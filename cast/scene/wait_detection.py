"""Who cannot act (dead or incapacitated), and the player's wait intent."""

from __future__ import annotations

import re
from types import MappingProxyType

from cast.schemas.action_plan import WaitPlan
from models.npc_card import NPCCard

# Incapacitating states force the player to WAIT.
_INCAPACITATING_STATES = frozenset(("unconscious", "stunned", "tied up", "frightened", "frozen"))

# Whole-message wait commands per language; ``/wait`` works in every language.
_WAIT_PHRASES: MappingProxyType[str, tuple[str, ...]] = MappingProxyType(
    {
        "English": (
            "wait",
            "i wait",
            "pass",
            "pass turn",
            "skip turn",
            "do nothing",
            "i do nothing",
            "stand still",
        ),
        "Russian": (
            "жду",
            "пас",
            "ничего не делаю",
            "я жду",
            "пропускаю ход",
            "стою на месте",
        ),
    }
)


def detect_wait_intent(text: str, language: str = "English") -> bool:
    """Return True if *text* is a wait/skip-turn command."""
    command = text.strip().lower()
    return re.match(r"/wait\b", command) is not None or command in _WAIT_PHRASES.get(language, ())


def is_dead(npc: NPCCard) -> bool:
    """Return True when the NPC's ``physical_status`` reads ``dead`` (case-insensitive)."""
    return npc.physical_status.lower() == "dead"


def is_incapacitated(physical_status: str) -> bool:
    """Return True if *physical_status* prevents acting."""
    return physical_status.lower() in _INCAPACITATING_STATES


def build_forced_wait_plan(reason: str) -> WaitPlan:
    """Build the WaitPlan the router would produce, skipping the LLM round-trip."""
    return WaitPlan(
        intent=f"wait ({reason})",
        delegate_to=["narrator"],
        time_cost_override=None,
        wait_reason=reason,
    )
