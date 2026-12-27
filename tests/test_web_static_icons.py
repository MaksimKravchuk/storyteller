"""Consumer-side guards on the shipped ``app.js``: icon tables and streamed turns.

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

from defaults.player_character import TEMPLATE_CHARACTER
from formatting.markdown_render import to_html
from models.game_state import GameState
from models.location import LOCATION_TYPES
from safety.moderator import Moderator
from safety.result import ModerationCategory, ModerationResult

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
    table = re.search(rf"const {table_name} = \{{(.*?)\}};", _app_js(), re.DOTALL)
    assert table is not None, f"{table_name} not found in app.js"
    return set(re.findall(r"(\w+):\s*svg\(", table.group(1)))


def _streaming_html(texts: list[str]) -> list[str]:
    source = re.search(r"function streamingHTML[\s\S]*?\n  }\n", _app_js())
    assert source is not None, "streamingHTML not found in app.js"
    script = f"{_ESCAPE_JS}\n{source.group(0)}\nconsole.log(JSON.stringify({json.dumps(texts)}.map(streamingHTML)));"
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

    @allure.title("Continuing a story mid-turn keeps the live reply and never opens a stale snapshot")
    def test_continue_pending_turn(self) -> None:
        source = re.findall(r"async function (?:submitTurn|runTurn|continueStory)\([\s\S]*?\n  }\n", _app_js())
        script = """
          const assert = require("node:assert/strict");
          const drafts = new Map(), pendingTurns = new Map(), reads = [], replies = [];
          const els = {log: {}, actionInput: {}};
          let currentGameId = "a", requestedStory = null, pending = false;
          let screen = "play", prevWorld = null, finish;
          const setScreen = name => { screen = name; requestedStory = null };
          const turnPending = () => pending, setTurnPending = on => { pending = on };
          const releaseComposer = () => setTurnPending(false);
          const showPending = () => ({remove() {}});
          const renderSnapshot = data => { currentGameId = data.id; pending = false; setScreen("play") };
          const renderCharacter = () => {}, renderWorld = () => {}, setOfflineNotice = () => {};
          const setStatus = () => {}, selectPane = () => {}, hide = () => {}, scrollToTurn = () => {};
          const appendTurnHTML = (role, text) => { replies.push(text); return {classList: {add() {}}} };
          const fetch = async (url, opts) => {
            if (opts) return {ok:true};
            reads.push(url);
            return {ok:true, json:async () => ({id:url.split("/").pop()})};
          };
          const readTurnStream = () => new Promise(resolve => {finish = resolve});
          const timeout = setTimeout(() => assert.fail("continuation stalled"), 3000);
          (async () => {
            const first = submitTurn({gesture:{}});
            setScreen("library");
            await continueStory("a");
            assert.deepEqual(reads, [], "the pre-turn snapshot would replace the live passage");
            assert.equal(screen, "play");
            assert(pending);
            finish({narration_html:"Ticket issued"});
            await first;
            assert.deepEqual(replies, ["Ticket issued"]);
            assert(!pending);

            const second = submitTurn({gesture:{}});
            setScreen("library");
            await continueStory("b");
            assert.equal(currentGameId, "b");
            setScreen("library");
            const back = continueStory("a");
            assert.deepEqual(reads, ["/api/games/b"]);
            finish({narration_html:"Saved while away"});
            await Promise.all([second, back]);
            assert.deepEqual(reads, ["/api/games/b", "/api/games/a"]);
            assert.equal(currentGameId, "a");
            assert.deepEqual(replies, ["Ticket issued"]);

            const third = submitTurn({gesture:{}});
            setScreen("library");
            await continueStory("b");
            setScreen("library");
            const superseded = continueStory("a");
            await continueStory("c");
            finish({narration_html:"Another late reply"});
            await Promise.all([third, superseded]);
            assert.equal(currentGameId, "c");
            assert.equal(reads.at(-1), "/api/games/c");
            assert.equal(pendingTurns.size, 0);
          })().catch(err => {console.error(err); process.exitCode = 1}).finally(() => clearTimeout(timeout));
        """
        subprocess.run(["node", "-e", "\n".join(source) + script], check=True, timeout=10)

    @allure.title("A rejected turn retracts its echo and restores only the originating story's draft")
    def test_failed_turn_recovers_draft(self) -> None:
        source = re.findall(r"async function (?:submitTurn|runTurn)\([\s\S]*?\n  }\n", _app_js())
        # Drive the actual request handler at its fetch boundary with a small DOM stand-in.
        script = """
          const assert = require("node:assert/strict");
          const drafts = new Map(), pendingTurns = new Map(), els = {actionInput: {value: ""}};
          let currentGameId = "a", echo, reject;
          const turnPending = () => false, isNetworkError = () => false;
          const setTurnPending = () => {}, releaseComposer = () => {}, selectPane = () => {};
          const hide = () => {}, setStatus = () => {}, scrollToTurn = () => {}, autosizeComposer = () => {};
          const escapeHTML = s => s, showPending = () => ({remove() {}});
          const appendTurnHTML = (_, text) => { echo = text; return {remove() {echo = null}} };
          const fetch = () => new Promise((_, fail) => {reject = fail});

          (async () => {
            drafts.set("a", "look");
            const first = submitTurn({action:"look"}, "look");
            assert.equal(echo, "look");
            assert(!drafts.has("a"));
            reject(new Error("rejected"));
            await first;
            assert.equal(echo, null);
            assert.equal(els.actionInput.value, "look");
            assert.equal(drafts.get("a"), "look");

            const second = submitTurn({action:"look"}, "look");
            currentGameId = "b";
            els.actionInput.value = "wait";
            reject(new Error("late rejection"));
            await second;
            assert.equal(els.actionInput.value, "wait");
            assert.equal(drafts.get("a"), "look");
          })().catch(err => {console.error(err); process.exitCode = 1});
        """
        subprocess.run(["node", "-e", "\n".join(source) + script], check=True, timeout=10)

    @allure.title("No prefix of a streamed passage shows a half-typed marker outside code spans")
    def test_prefixes_hide_unpaired_markers(self) -> None:
        previews = _streaming_html([_PASSAGE[:end] for end in range(1, len(_PASSAGE) + 1)])
        for preview in previews:
            outside_code = re.sub(r"<code>.*?</code>", "", preview)
            assert not re.search(r"[*`]|(?<![A-Za-z0-9_])_(?!\s)", outside_code), preview


@allure.story("Static shell")
@allure.title("Saved Russian stories switch the controls and use Russian turn counts")
@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_play_language() -> None:
    script = _APP_JS.with_name("i18n.js")
    assert script.is_file()
    assert "/static/i18n.js" in _APP_JS.with_name("sw.js").read_text()
    source = (
        script.read_text()
        + """
        const assert = require("node:assert/strict");
        const ui = storyLanguage("Russian");
        assert.equal(ui.text("Approach & talk"), "Заговорить");
        assert.equal(ui.text("What do you do?"), "Что вы делаете?");
        assert.deepEqual([1, 2, 5, 11, 21, 112].map(ui.turns),
          ["1 ход", "2 хода", "5 ходов", "11 ходов", "21 ход", "112 ходов"]);
        assert.equal(storyLanguage("English").turns(1), "1 turn");
        assert.equal(storyLanguage("English").text("Map"), "Map");
    """
    )
    subprocess.run(["node", "-e", source], check=True, timeout=10)


@allure.story("Static shell")
@allure.title("The example character is inserted in the selected story language")
@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_character_template_language() -> None:
    handler = re.search(r"async function onUseTemplate[\s\S]*?\n  }\n", _app_js())
    assert handler
    source = (
        _APP_JS.with_name("i18n.js").read_text()
        + handler.group()
        + f"const template = {TEMPLATE_CHARACTER.model_dump_json()};"
        + """
        const assert = require("node:assert/strict");
        const ui = storyLanguage("Russian");
        const els = {charAppearance:{}, charInventory:{}};
        const setStatus = () => {}, setOfflineNotice = () => {};
        const fetch = async () => ({ok:true, json:async () => template});
        onUseTemplate().then(() => {
          assert.match(els.charAppearance.value, /волосы/);
          assert.equal(els.charInventory.value, "смартфон, кошелёк, ключи, блокнот, ручка");
        }).catch(err => {console.error(err); process.exitCode = 1});
        """
    )
    subprocess.run(["node", "-e", source], check=True, timeout=10)


@allure.story("Static shell")
@allure.title("Russian feedback preserves each moderation explanation and support guidance")
@pytest.mark.skipif(shutil.which("node") is None, reason="node is not installed")
def test_moderation_refusals() -> None:
    moderator = Moderator(providers=[])
    refusals = {
        category.value: moderator.refusal_message(
            ModerationResult(flagged=True, severities={}, triggering_categories=(category,))
        )
        for category in ModerationCategory
    }
    source = (
        _APP_JS.with_name("i18n.js").read_text()
        + f"const refusals = {json.dumps(refusals)};"
        + """
        const assert = require("node:assert/strict");
        const ui = storyLanguage("Russian");
        for (const [category, message] of Object.entries(refusals)) {
          const label = ui.status(message);
          assert.notEqual(label, message);
          assert.doesNotMatch(label, /Попробуйте ещё раз/);
          assert.match(label, /другое действие/);
          for (const prefix of ["Error", "Failed to start game", "Could not paint the poster"]) {
            assert.ok(ui.status(prefix + ": " + message).includes(label), category);
          }
          assert.equal(storyLanguage("English").status(message), message);
        }
        assert.match(ui.status(refusals.self_harm), /близкому человеку.*кризисн/);
        assert.match(ui.status(refusals.prompt_injection), /правила/);
        assert.match(ui.status(refusals.sexual_minors), /несовершеннолетн/);
        assert.doesNotMatch(ui.status("Error: internal details"), /internal details/);
        """
    )
    subprocess.run(["node", "-e", source], check=True, timeout=10)
