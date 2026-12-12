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
from pathlib import Path

from prompts.base_template import PromptSection, PromptTemplate

_PROMPTS_DIR = Path(__file__).parent
_HEADING = re.compile(r"^(#{1,2}) (\w+)(?: \[([\w, ]*)\])?$", re.MULTILINE)
_VAR_NAME = re.compile(r"\w+")


@dataclasses.dataclass
class _Block:
    text: str
    sections: list[PromptSection] = dataclasses.field(default_factory=list)


@dataclasses.dataclass
class _Catalog:
    source: str
    blocks: dict[str, _Block] = dataclasses.field(default_factory=dict)
    current: _Block | None = None

    def add(self, level: str, name: str, explicit_vars: str | None, body: str) -> None:
        if level == "#":
            self.add_block(name, body.strip("\n"))
        else:
            self.add_section(name, explicit_vars, body.strip("\n"))

    def add_block(self, name: str, body: str) -> None:
        if name in self.blocks:
            raise ValueError(f"{self.source}: duplicate block '{name}'")
        self.current = _Block(body)
        self.blocks[name] = self.current

    def add_section(self, name: str, explicit_vars: str | None, body: str) -> None:
        block = self.current
        if block is None or block.text:
            raise ValueError(f"{self.source}: section '{name}' must follow a '# block' heading directly")
        if any(section.name == name for section in block.sections):
            raise ValueError(f"{self.source}: duplicate section '{name}'")
        required_vars = None if explicit_vars is None else _VAR_NAME.findall(explicit_vars)
        block.sections.append(PromptSection(name, body, required_vars))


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


def _parse(source: str, text: str) -> dict[str, _Block]:
    preamble, *parts = _HEADING.split(text)
    if preamble.strip():
        raise ValueError(f"{source}: text before the first '# block' heading")
    catalog = _Catalog(source)
    for index in range(0, len(parts), 4):
        catalog.add(*parts[index : index + 4])
    return catalog.blocks
