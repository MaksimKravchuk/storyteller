from __future__ import annotations

import inspect
import string
from dataclasses import dataclass

_FORMATTER = string.Formatter()


def placeholders(template: str) -> list[str]:
    """``{placeholder}`` names in order of first appearance (``{{escaped}}`` braces are ignored)."""
    fields = (parsed[1] for parsed in _FORMATTER.parse(template))
    return list(dict.fromkeys(field for field in fields if field))


@dataclass(init=False)
class PromptSection:
    """A named, reusable block of prompt text.

    ``template`` uses Python str.format() placeholders, e.g. ``{setting_name}``.
    ``required_vars`` lists the placeholder names this section needs; it is
    inferred from the placeholders unless given explicitly.
    """

    name: str
    template: str
    required_vars: list[str]

    def __init__(self, name: str, template: str, required_vars: list[str] | None = None) -> None:
        self.name = name
        self.template = template
        self.required_vars = placeholders(template) if required_vars is None else required_vars

    def render(self, **kwargs: str) -> str:
        missing = [required_var for required_var in self.required_vars if required_var not in kwargs]
        if missing:
            raise ValueError(f"Missing template variables for section '{self.name}': {missing}")
        return self.template.format(**kwargs)


NamedText = tuple[str, str]
NamedTextWithVars = tuple[str, str, list[str]]
SectionSpec = PromptSection | NamedText | NamedTextWithVars


class PromptTemplate:
    """Composable prompt built from ordered sections.

    Sections whose required variables are all present are rendered and joined.
    Sections with missing variables are silently skipped, making the template
    adapt to partial context (e.g. no scene info on the first turn).
    """

    def __init__(
        self,
        sections: list[PromptSection] | None = None,
        separator: str = "\n\n",
    ):
        self._sections: list[PromptSection] = list(sections or [])
        self._separator = separator

    @classmethod
    def from_sections(
        cls,
        *sections: SectionSpec,
        separator: str = "\n\n",
    ) -> PromptTemplate:
        """Build a template from sections or ``(name, text[, required_vars])`` tuples.

        Tuple texts go through :func:`inspect.cleandoc`, so they may be
        indented triple-quoted blocks; pass a :class:`PromptSection` for text
        that must keep leading indentation or surrounding blank lines.
        """
        return cls([_to_section(spec) for spec in sections], separator)

    def render(self, **kwargs: str) -> str:
        """Render all sections whose required vars are satisfied."""
        parts: list[str] = []
        for section in self._sections:
            if all(required_var in kwargs for required_var in section.required_vars):
                parts.append(section.render(**kwargs))
        return self._separator.join(parts)

    @property
    def required_vars(self) -> set[str]:
        """Union of all required vars across every section."""
        all_vars: set[str] = set()
        for section in self._sections:
            all_vars.update(section.required_vars)
        return all_vars

    def __repr__(self) -> str:
        names = [section.name for section in self._sections]
        return f"PromptTemplate(sections={names})"


def _to_section(spec: SectionSpec) -> PromptSection:
    if isinstance(spec, PromptSection):
        return spec
    name, text, *explicit_vars = spec
    return PromptSection(name, inspect.cleandoc(text), *explicit_vars)
