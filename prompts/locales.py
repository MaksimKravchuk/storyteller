"""Map a player's free-form ``language`` string ("English", "русский", ...) onto a supported prompt locale."""

from __future__ import annotations

import enum
from collections.abc import Callable, Mapping
from typing import TypeVar

_CatalogT = TypeVar("_CatalogT")


class Locale(enum.StrEnum):
    ENGLISH = "english"
    RUSSIAN = "russian"


DEFAULT_LOCALE = Locale.ENGLISH

_LOCALE_ALIASES = {
    "english": Locale.ENGLISH,
    "en": Locale.ENGLISH,
    "eng": Locale.ENGLISH,
    "russian": Locale.RUSSIAN,
    "ru": Locale.RUSSIAN,
    "rus": Locale.RUSSIAN,
    "русский": Locale.RUSSIAN,
    "русский язык": Locale.RUSSIAN,
}


def resolve_locale(language: str | None) -> Locale:
    """Return the locale of *language*; unknown or empty values fall back to English, never raise."""
    return _LOCALE_ALIASES.get((language or "").strip().lower(), DEFAULT_LOCALE)


def make_locale_lookup(catalog: Mapping[Locale, _CatalogT]) -> Callable[[str | None], _CatalogT]:
    """Return a function from a player language to its *catalog* entry."""
    return lambda language: catalog[resolve_locale(language)]
