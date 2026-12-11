"""Golden render-equivalence guard for every prompt in ``prompts/`` (EN and RU).

Any change to a section name, ``required_vars`` or a single rendered
character of any prompt flips a hash here. After an intentional prompt
edit, regenerate with ``uv run python -m tests.prompts._render_snapshot``.
"""

from __future__ import annotations

import json

import allure

from tests.prompts import _render_snapshot

pytestmark = [
    allure.epic("Narrative Delivery"),
    allure.feature("Prompt templates"),
    allure.story("Render equivalence"),
]


@allure.title("Every EN/RU prompt renders character-for-character as recorded in the golden file")
def test_prompt_renders_match_golden() -> None:
    golden = json.loads(_render_snapshot.GOLDEN_PATH.read_text())
    current = _render_snapshot.hash_snapshot(_render_snapshot.build_snapshot())
    assert sorted(current.keys() - golden.keys()) == []
    assert sorted(golden.keys() - current.keys()) == []
    assert [key for key in sorted(golden) if golden[key] != current[key]] == []
