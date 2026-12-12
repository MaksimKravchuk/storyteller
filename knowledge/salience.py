"""Salience presets for newly-created memories; higher values stay longer in an NPC's recall set.

Values are spread across 0–1 so a pivotal-but-stale event can outrank a routine-but-fresh one.
"""

from __future__ import annotations

# Small-talk must not crowd out witnessed events of consequence.
ROUTINE_DIALOGUE = 0.4

# A bystander doesn't own the exchange, so it ranks below the targeted summary.
OVERHEARD = 0.3

OBJECT_INTERACTION = 0.5

COMBAT = 0.85

# Retaliation is combat by another name.
RETALIATION = 0.85

# Off-camera scheduled events: more than chitchat, less than a clash you saw.
REMOTE_EVENT = 0.6

# Out-of-era concepts: must survive the recall cut long enough for the anachronism familiarity discount.
ANACHRONISM_ENCOUNTER = 0.6

# Neutral midpoint; used only when a caller can't classify the event.
DEFAULT = 0.5
