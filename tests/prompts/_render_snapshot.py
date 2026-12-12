"""Deterministic snapshot of every prompt in ``prompts/`` (EN and RU).

Walks every public module-level prompt constant and every locale bundle,
recording section names, ``required_vars`` and the exact rendered text for
full, empty, half, leave-one-out and only-one kwargs. Golden SHA-256 hashes
live in ``render_golden.json``; regenerate them after an intentional prompt
edit with ``uv run python -m tests.prompts._render_snapshot``.
"""

from __future__ import annotations

import dataclasses
import functools
import hashlib
import importlib
import inspect
import json
import pkgutil
import re
import string
from collections.abc import Callable, Iterable, Mapping
from pathlib import Path

from prompts.base_template import PromptSection, PromptTemplate

GOLDEN_PATH = Path(__file__).with_name("render_golden.json")
_LANGUAGES = ("English", "Russian", "Esperanto", "ru", "")
_FORMATTER = string.Formatter()
_NON_WORD = re.compile(r"\W")
Pair = tuple[str, str]


def _placeholders(text: str) -> set[str]:
    return {field for _, field, _, _ in _FORMATTER.parse(text) if field}


def _fill(names: Iterable[str]) -> dict[str, str]:
    return {name: f"⟨{name}⟩" for name in sorted(names)}


def _attempt(render: Callable[[], str]) -> str:
    try:
        return render()
    except (KeyError, ValueError, IndexError) as exc:
        return f"!{type(exc).__name__}: {exc}"


def _every_var(section: PromptSection) -> set[str]:
    return _placeholders(section.template) | set(section.required_vars)


@dataclasses.dataclass(frozen=True)
class Leaf:
    """Final recorded text (as opposed to a child object to walk)."""

    text: str


@functools.singledispatch
def _cases(obj: object) -> dict[str, object]:
    """Return ``{suffix: text-or-child}``; children are walked recursively."""
    if dataclasses.is_dataclass(obj) and not isinstance(obj, type):
        fields = {f".{field.name}": getattr(obj, field.name) for field in dataclasses.fields(obj)}
        return {".<type>": Leaf(type(obj).__qualname__), **fields}
    return {}


@_cases.register
def _section(section: PromptSection) -> dict[str, object]:
    return {
        ".name": Leaf(section.name),
        ".required_vars": Leaf(json.dumps(section.required_vars)),
        ".template": Leaf(section.template),
        ".render[empty]": Leaf(_attempt(section.render)),
        ".render[full]": Leaf(_attempt(functools.partial(section.render, **_fill(_every_var(section))))),
    }


@_cases.register
def _template(template: PromptTemplate) -> dict[str, object]:
    sections = template._sections
    every = sorted(set().union(*map(_every_var, sections)))
    subsets: dict[str, list[str]] = {"full": every, "empty": [], "half": every[::2]}
    for var in sorted(template.required_vars):
        subsets[f"without:{var}"] = [other for other in every if other != var]
        subsets[f"only:{var}"] = [var]
    cases: dict[str, object] = {
        ".repr": Leaf(repr(template)),
        ".required_vars": Leaf(json.dumps(sorted(template.required_vars))),
    }
    cases.update({f".section[{index}]": section for index, section in enumerate(sections)})
    for label, names in subsets.items():
        cases[f".render[{label}]"] = Leaf(_attempt(functools.partial(template.render, **_fill(names))))
    return cases


@_cases.register
def _text(text: str) -> dict[str, object]:
    rendered = _attempt(functools.partial(text.format, **_fill(_placeholders(text))))
    return {"": Leaf(text), ".format[full]": Leaf(rendered)}


@_cases.register(Mapping)
def _mapping(mapping: Mapping[object, object]) -> dict[str, object]:
    return {f"[{key!s}]": item for key, item in mapping.items()}


@_cases.register(tuple)
@_cases.register(list)
def _sequence(items: list[object]) -> dict[str, object]:
    return {f"[{index}]": item for index, item in enumerate(items)}


def _walk(prefix: str, obj: object, out: dict[str, str]) -> None:
    for suffix, child in _cases(obj).items():
        if isinstance(child, Leaf):
            out[f"{prefix}{suffix}"] = child.text
        else:
            _walk(f"{prefix}{suffix}", child, out)


def _public_members(module_name: str) -> list[tuple[str, object]]:
    module = importlib.import_module(f"prompts.{module_name}")
    return [
        (name, obj)
        for name, obj in inspect.getmembers(module)
        if not (name.startswith("_") or inspect.isclass(obj) or inspect.ismodule(obj))
    ]


def _walk_member(prefix: str, obj: object, out: dict[str, str]) -> None:
    if prefix.rpartition(".")[2].startswith("get_") and callable(obj):
        for language in _LANGUAGES:
            _walk(f"{prefix}({language!r})", obj(language), out)
    else:
        _walk(prefix, obj, out)


def build_snapshot() -> dict[str, str]:
    """Return ``{key: exact text}`` for every public prompt surface."""
    out: dict[str, str] = {}
    package = importlib.import_module("prompts")
    for info in sorted(pkgutil.iter_modules(package.__path__), key=lambda module_info: module_info.name):
        for name, obj in _public_members(info.name):
            _walk_member(f"{info.name}.{name}", obj, out)
    return out


def _member_of(key: str) -> str:
    """``module.member`` prefix of a snapshot key (members are identifiers)."""
    module, _, rest = key.partition(".")
    member = _NON_WORD.split(rest, maxsplit=1)[0]
    return f"{module}.{member}"


def hash_snapshot(snapshot: dict[str, str]) -> dict[str, str]:
    """Map each ``module.member`` to the SHA-256 of all its sorted ``(key, exact text)`` pairs."""
    groups: dict[str, list[Pair]] = {}
    for key, text in snapshot.items():
        groups.setdefault(_member_of(key), []).append((key, text))
    return {
        member: hashlib.sha256(
            json.dumps(sorted(items), ensure_ascii=False, separators=(",", ":")).encode(),
        ).hexdigest()
        for member, items in groups.items()
    }


if __name__ == "__main__":
    golden = json.dumps(hash_snapshot(build_snapshot()), indent=1, sort_keys=True)
    GOLDEN_PATH.write_text(f"{golden}\n")
