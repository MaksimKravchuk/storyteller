"""Language-aware lemmatization for entity markup: pymorphy3 for Russian, exact lowercase otherwise."""

from __future__ import annotations

from collections.abc import Callable
from functools import lru_cache
from typing import TYPE_CHECKING

from loguru import logger

from prompts.locales import Locale, resolve_locale

if TYPE_CHECKING:
    from pymorphy3 import MorphAnalyzer

Lemmatizer = Callable[[str], str]
NounTest = Callable[[str], bool]


def pick_lemmatizer(language: str) -> Lemmatizer:
    """Return the lemmatization callable for ``language``."""
    analyzer = _analyzer_for(language)
    if analyzer is None:
        return str.lower

    def lemma(token: str) -> str:
        parses = analyzer.parse(token)
        return parses[0].normal_form if parses else token.lower()

    return lemma


def pick_noun_test(language: str) -> NounTest | None:
    """Return a "is this token a noun?" check, or ``None`` where callers must rely on word order.

    Only Russian has a part-of-speech tagger; its best parse decides.
    """
    analyzer = _analyzer_for(language)
    if analyzer is None:
        return None

    def is_noun(token: str) -> bool:
        parses = analyzer.parse(token)
        return bool(parses) and parses[0].tag.POS == "NOUN"

    return is_noun


def _analyzer_for(language: str) -> MorphAnalyzer | None:
    return _russian_analyzer() if resolve_locale(language) is Locale.RUSSIAN else None


@lru_cache(maxsize=1)
def _russian_analyzer() -> MorphAnalyzer | None:
    """Return the shared analyzer; a broken install logs an error and degrades to exact match, never raises."""
    try:
        import pymorphy3

        return pymorphy3.MorphAnalyzer()
    except Exception:
        logger.exception("pymorphy3 failed to load — Russian entity_markup degrading to exact-lowercase.")
        return None
