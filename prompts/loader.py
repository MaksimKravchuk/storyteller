"""Load declarative prompt catalogs from ``prompts/<lang>/<agent>.md``.

File format:

- ``# block`` starts a named block (one per bundle field: ``system``,
  ``narrate``, ``offscreen_outcomes``, ...).
- ``## section`` inside a block starts a section; its body runs to the next
  heading. ``## section [var_a, var_b]`` pins ``required_vars`` explicitly;
  otherwise they are inferred from the ``{placeholders}``.
- A block without sections is a plain text block.

Bodies are kept verbatim except for the blank lines around them, so
leading indentation survives. Text is ``str.format``-ed, so literal
braces are written ``{{ }}``.
"""

from __future__ import annotations

import dataclasses
import re
from collections.abc import Callable
from pathlib import Path
from typing import TypeVar

from prompts.base_template import PromptSection, PromptTemplate
from prompts.locales import Locale, make_locale_lookup

_PROMPTS_DIR = Path(__file__).parent
_HEADING = re.compile(r"^(#{1,2}) (\w+)(?: \[([\w, ]*)\])?$", re.MULTILINE)
_BundleT = TypeVar("_BundleT")


@dataclasses.dataclass
class _Block:
    text: str
    sections: list[PromptSection] = dataclasses.field(default_factory=list)


class PromptFile:
    """Parsed blocks of one ``<lang>/<agent>.md`` catalog."""

    def __init__(self, source: str, text: str) -> None:
        self._source = source
        self._blocks = _parse(source, text)

    def text(self, block: str) -> str:
        """Return a plain text block verbatim."""
        parsed = self._blocks[block]
        if parsed.sections:
            raise ValueError(f"{self._source}: block '{block}' has sections, not plain text")
        return parsed.text

    def texts(self, block: str) -> dict[str, str]:
        """Return a block's sections as ``{section name: body}``."""
        return {section.name: section.template for section in self._sections(block)}

    def template(self, *blocks: str) -> PromptTemplate:
        """Return a template made of the sections of *blocks*, in order."""
        return PromptTemplate([section for block in blocks for section in self._sections(block)])

    def _sections(self, block: str) -> list[PromptSection]:
        sections = self._blocks[block].sections
        if not sections:
            raise ValueError(f"{self._source}: block '{block}' has no sections")
        return sections


def load_prompts(agent: str, lang: str) -> PromptFile:
    """Load ``prompts/<lang>/<agent>.md``."""
    path = _PROMPTS_DIR / lang / f"{agent}.md"
    return PromptFile(f"{lang}/{agent}.md", path.read_text(encoding="utf-8"))


def make_bundle_lookup(agent: str, build: Callable[[PromptFile], _BundleT]) -> Callable[[str | None], _BundleT]:
    """Build *agent*'s bundle for every locale and return the lookup from a player language."""
    return make_locale_lookup(
        {Locale.ENGLISH: build(load_prompts(agent, "en")), Locale.RUSSIAN: build(load_prompts(agent, "ru"))}
    )


def _parse(source: str, text: str) -> dict[str, _Block]:
    preamble, *parts = _HEADING.split(text)
    if preamble.strip():
        raise ValueError(f"{source}: text before the first '# block' heading")
    blocks: dict[str, _Block] = {}
    current: _Block | None = None
    for index in range(0, len(parts), 4):
        level, name, explicit_vars, body = parts[index : index + 4]
        body = body.strip("\n")
        if level == "#":
            if name in blocks:
                raise ValueError(f"{source}: duplicate block '{name}'")
            current = blocks[name] = _Block(body)
            continue
        if current is None or current.text:
            raise ValueError(f"{source}: section '{name}' must follow a '# block' heading directly")
        if any(section.name == name for section in current.sections):
            raise ValueError(f"{source}: duplicate section '{name}'")
        # re.split yields None for a group that did not match, which typeshed does not model.
        required_vars = re.findall(r"\w+", explicit_vars) if explicit_vars is not None else None
        current.sections.append(PromptSection(name, body, required_vars))
    return blocks
