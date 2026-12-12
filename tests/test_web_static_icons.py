"""Consumer-side guards on the shipped ``app.js``: icon tables and the live stream preview.

The player UI renders location types and times of day as inline-SVG icons
(ADR-0019) instead of printing the English slugs. The icon tests read the icon
tables out of ``app.js`` and compare their keys to the vocabularies the backend
actually emits, so a new slug cannot silently render without an icon.

While Narrator prose streams, the web client previews it with ``streamingHTML``,
a JS port of ``formatting.markdown_render``'s inline subset. The preview tests run
that function from ``app.js`` under node, so the preview cannot drift from the
final HTML that replaces it or leak half-typed markers mid-stream.
"""

from __future__ import annotations

import functools
import json
import re
import shutil
import subprocess
from pathlib import Path

import allure
import pytest

from formatting.markdown_render import to_html
from models.game_state import GameState
from models.location import LOCATION_TYPES

pytestmark = [
    allure.epic("Player Interfaces"),
    allure.feature("Web UI"),
]

_APP_JS = Path(__file__).resolve().parents[1] / "interfaces" / "web" / "static" / "app.js"
_HOURS_PER_DAY = 24
_ESCAPE_JS = 'const escapeHTML = (t) => t.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");'
_PASSAGE = 'The **harbourmaster** looks up, *rain dripping*. A note reads `_ACCESS_DENIED`. "_Nobody_ sails," he says.'
_COMPLETE = (
    _PASSAGE,
    "**Bold** and *soft* and `sign` and _quiet_",
    "snake_case_name and a _ b",
    "<script>alert(1)</script> & `*literal*`",
)


@functools.cache
def _app_js() -> str:
    return _APP_JS.read_text(encoding="utf-8")


def _icon_table_keys(table_name: str) -> set[str]:
    table = re.search(r"const {0} = \{{(.*?)\}};".format(table_name), _app_js(), re.DOTALL)
    assert table is not None, "{0} not found in app.js".format(table_name)
    return set(re.findall(r"(\w+):\s*svg\(", table.group(1)))


def _streaming_html(texts: list[str]) -> list[str]:
    source = re.search(r"function streamingHTML[\s\S]*?\n  }\n", _app_js())
    assert source is not None, "streamingHTML not found in app.js"
    script = "{0}\n{1}\nconsole.log(JSON.stringify({2}.map(streamingHTML)));".format(
        _ESCAPE_JS,
        source.group(0),
        json.dumps(texts),
    )
    node = subprocess.run(["node", "-e", script], capture_output=True, text=True, check=True)
    return json.loads(node.stdout)


@allure.story("Static shell")
class TestIconTables:
    """Every backend slug has an icon in the shipped client."""

    @allure.title("Static web client draws an icon for every location type the backend normalises to")
    def test_place_icons_cover_location_types(self) -> None:
        assert _icon_table_keys("PLACE_ICONS") == set(LOCATION_TYPES)

    @allure.title("Static web client draws an icon for every time-of-day label the game clock produces")
    def test_daypart_icons_cover_game_clock_labels(self, game_state: GameState) -> None:
        labels = set()
        for _ in range(_HOURS_PER_DAY):
            game_state.advance_clock(1)
            labels.add(game_state.game_time)
        assert _icon_table_keys("DAYPART_ICONS") == labels


@allure.story("Streamed turn")
@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
class TestStreamingPreview:
    """The JS stream preview agrees with the server-side markdown renderer."""

    @allure.title("A fully streamed passage previews exactly as the server renders it")
    def test_complete_text_matches_server_renderer(self) -> None:
        expected = [to_html(text).removeprefix("<p>").removesuffix("</p>") for text in _COMPLETE]
        assert _streaming_html(list(_COMPLETE)) == expected

    @allure.title("No prefix of a streamed passage shows a half-typed marker outside code spans")
    def test_prefixes_hide_unpaired_markers(self) -> None:
        previews = _streaming_html([_PASSAGE[:end] for end in range(1, len(_PASSAGE) + 1)])
        for preview in previews:
            outside_code = re.sub(r"<code>.*?</code>", "", preview)
            assert not re.search(r"[*`]|(?<![A-Za-z0-9_])_(?!\s)", outside_code), preview
