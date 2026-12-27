"""Locale-aware action phrases for structured player gestures.

Tapped entities arrive as language-neutral gestures; the action is composed in the
session language so no English verb leaks into non-English play (ADR-0006 / ADR-0010).
Russian names are not declined (nominative only), as in :mod:`cast.performers.narrator_labels`.
"""

from __future__ import annotations

from dataclasses import dataclass

from prompts.locales import Locale, make_locale_lookup


@dataclass(frozen=True)
class GesturePhrases:
    """Action phrases for one locale; each field is a format string with a ``{0}`` target-name slot."""

    examine: str  # "examine {0}"
    talk: str  # "talk to {0}"
    attack: str  # "attack {0}"
    steal: str  # "steal from {0}"
    move: str  # "go to {0}"


_ENGLISH = GesturePhrases(
    examine="examine {0}",
    talk="talk to {0}",
    attack="attack {0}",
    steal="steal from {0}",
    move="go to {0}",
)


_RUSSIAN = GesturePhrases(
    examine="Осмотреть — {0}",
    talk="Поговорить — {0}",
    attack="Напасть — {0}",
    steal="Обокрасть — {0}",
    move="Идти — {0}",
)


get_gesture_phrases = make_locale_lookup(
    {
        Locale.ENGLISH: _ENGLISH,
        Locale.RUSSIAN: _RUSSIAN,
    }
)
