"""Tests for :mod:`prompts.loader` — the ``prompts/<lang>/<agent>.md`` parser."""

from __future__ import annotations

from pathlib import Path

import allure
import pytest

from prompts.loader import PromptFile, load_prompts

pytestmark = [
    allure.epic("Narrative Delivery"),
    allure.feature("Prompt templates"),
    allure.story("Markdown prompt loader"),
]

_PROMPTS_DIR = Path(__file__).resolve().parents[1] / "prompts"

_CATALOG = """# system

## role

You are {name} in {place}.

Second paragraph.

## goal_outcome

  Indented: {outcome}.

## task [b, a]

Uses {a} then {b}.

# review

Return {{"score": {score}}}.

# outcomes

## caught_up

caught up with {detail}

## at_ease

rested
"""


def _parse(text: str) -> PromptFile:
    return PromptFile("test.md", text)


@allure.title("Sections parse in order with bodies kept verbatim")
def test_sections_parse_in_order() -> None:
    template = _parse(_CATALOG).template("system")

    assert repr(template) == "PromptTemplate(sections=['role', 'goal_outcome', 'task'])"
    assert template.render(name="Ann", place="Rome", outcome="o", a="A", b="B") == (
        "You are Ann in Rome.\n\nSecond paragraph.\n\n  Indented: o.\n\nUses A then B."
    )


@allure.title("required_vars are inferred unless pinned in the heading")
def test_required_vars_inferred_or_explicit() -> None:
    sections = _parse(_CATALOG).template("system")._sections

    assert [section.required_vars for section in sections] == [["name", "place"], ["outcome"], ["b", "a"]]


@allure.title("Leading indentation of a section body survives")
def test_leading_whitespace_preserved() -> None:
    assert _parse(_CATALOG).template("system")._sections[1].template == "  Indented: {outcome}."


@allure.title("Plain text and keyed blocks are returned verbatim")
def test_text_and_texts_blocks() -> None:
    prompt_file = _parse(_CATALOG)

    assert prompt_file.text("review") == 'Return {{"score": {score}}}.'
    assert prompt_file.texts("outcomes") == {"caught_up": "caught up with {detail}", "at_ease": "rested"}


@allure.title("template() concatenates several blocks in order")
def test_template_composes_blocks() -> None:
    template = _parse(_CATALOG).template("outcomes", "system")

    assert repr(template) == "PromptTemplate(sections=['caught_up', 'at_ease', 'role', 'goal_outcome', 'task'])"


@allure.title("Asking for the wrong block kind raises ValueError")
@pytest.mark.parametrize(
    ("method", "block"),
    [("text", "system"), ("template", "review"), ("texts", "review")],
)
def test_wrong_block_kind_raises(method: str, block: str) -> None:
    with pytest.raises(ValueError, match=f"test.md: block '{block}'"):
        getattr(_parse(_CATALOG), method)(block)


@allure.title("Unknown block names raise KeyError")
def test_unknown_block_raises() -> None:
    with pytest.raises(KeyError):
        _parse(_CATALOG).text("missing")


@allure.title("Malformed catalogs are rejected with the file name in the error")
@pytest.mark.parametrize(
    ("text", "message"),
    [
        ("stray text\n# system\n", "text before the first"),
        ("## role\nbody\n", "must follow a '# block' heading"),
        ("# system\nintro\n## role\nbody\n", "must follow a '# block' heading"),
        ("# system\n## role\na\n## role\nb\n", "duplicate section 'role'"),
        ("# review\na\n# review\nb\n", "duplicate block 'review'"),
    ],
)
def test_malformed_catalog_raises(text: str, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        _parse(text)


@allure.title("An empty file has no blocks")
def test_empty_file_has_no_blocks() -> None:
    with pytest.raises(KeyError):
        _parse("\n").text("system")


@allure.title("A missing catalog file raises FileNotFoundError")
def test_missing_file_raises() -> None:
    with pytest.raises(FileNotFoundError):
        load_prompts("no_such_agent", "en")


@allure.title("Every EN catalog has an RU twin with the same blocks and sections")
def test_locale_directories_match() -> None:
    en_names = sorted(path.stem for path in (_PROMPTS_DIR / "en").glob("*.md"))

    assert en_names == sorted(path.stem for path in (_PROMPTS_DIR / "ru").glob("*.md"))
    for agent in en_names:
        en_file, ru_file = load_prompts(agent, "en"), load_prompts(agent, "ru")
        assert _shape(en_file) == _shape(ru_file), agent


def _shape(prompt_file: PromptFile) -> dict[str, object]:
    return {
        name: [(section.name, section.required_vars) for section in block.sections]
        for name, block in prompt_file._blocks.items()
    }
