"""Helpers for projecting :class:`models.game_state.PlayerState` into prompt context."""

from __future__ import annotations

from dataclasses import dataclass
from types import MappingProxyType
from typing import Any

_DEFAULT_APPEARANCE = "unremarkable"
_DEFAULT_INVENTORY = "nothing of note"

# Verb per player action_type; unknown types fall back to ``does``.
_VERB_BY_ACTION_TYPE: MappingProxyType[str, str] = MappingProxyType(
    {
        "TALK": "says",
        "ATTACK": "attacks",
        "INTIMIDATE": "snarls",
        "PERSUADE": "urges",
        "DECEIVE": "claims",
        "STEALTH": "slips through, doing",
        "EXPLORE": "looks around, doing",
        "LOOK": "looks around, doing",
        "MOVE": "moves, doing",
        "IDLE": "does",
        "PLAYER_INPUT": "does",
    },
)
_DEFAULT_VERB = "does"

# Verbs whose ``text`` is quoted as direct speech.
_SPEECH_VERBS: frozenset[str] = frozenset(("says", "snarls", "urges", "claims"))


def format_player_appearance(player: Any) -> str:
    """Return appearance or a fallback; never ``None`` (scene-log rendering relies on it)."""
    return player.appearance or _DEFAULT_APPEARANCE


def is_default_appearance(appearance: str) -> bool:
    """True when *appearance* is the uninformative placeholder fallback."""
    return appearance == _DEFAULT_APPEARANCE


def format_player_inventory(player: Any) -> str:
    """Return inventory comma-joined or a fallback so the PromptSection always renders."""
    if not player.inventory:
        return _DEFAULT_INVENTORY
    return ", ".join(player.inventory)


@dataclass(frozen=True)
class PlayerUtterance:
    """Literary rendering of a player action — the single way NPC prompts see what the player did.

    Appearance goes into the sentence as a gender-neutral "The {appearance}"; the placeholder
    appearance falls back to ``Player {verb}: {text}``.
    """

    appearance: str
    action_type: str
    text: str

    def render(self) -> str:
        """Return the literary sentence for this utterance."""
        verb = _VERB_BY_ACTION_TYPE.get(self.action_type.upper(), _DEFAULT_VERB)
        body = '"{0}"'.format(self.text) if verb in _SPEECH_VERBS else self.text
        if self.appearance and self.appearance != _DEFAULT_APPEARANCE:
            return "The {0} {1}: {2}".format(self.appearance, verb, body)
        return "Player {0}: {1}".format(verb, body)


def render_player_entry(action_type: str, description: str, appearance: str) -> str:
    """Render a player scene-log entry through :class:`PlayerUtterance`."""
    return PlayerUtterance(appearance=appearance, action_type=action_type, text=description).render()
