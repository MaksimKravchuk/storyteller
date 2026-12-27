"""Tests for :func:`formatting.entity_markup.wrap_entities`.

Verifies that the deterministic post-match wraps alias hits in
``<span class="poi">`` markers, respects HTML tag boundaries, resolves
overlapping aliases longest-first, and crucially handles Russian
inflection via pymorphy3 so "вооружённый мужчина" matches every
grammatical case the narrator produces.
"""

from __future__ import annotations

import allure
import pytest

from formatting.entity_markup import wrap_entities
from formatting.markdown_render import to_html
from models.visible_entity import VisibleEntity

_NPC = VisibleEntity(kind="npc", id="npc-1", names=["an armed man"])
_NPC_RU = VisibleEntity(kind="npc", id="npc-1", names=["вооружённый мужчина"])
_POI = VisibleEntity(kind="poi", id="poi-1", names=["fireplace", "the hearth"])


@allure.epic("Narrator & UI")
@allure.feature("Entity markup post-match")
class TestWrapEntities:
    @allure.story("English")
    @allure.title("A single English alias is wrapped with the entity's kind and id")
    def test_english_basic(self):
        html = "<p>You see an armed man by the door.</p>"
        wrapped = wrap_entities(html, [_NPC], "English")
        assert '<span class="poi" data-kind="npc" data-id="npc-1">an armed man</span>' in wrapped

    @allure.story("Longest-first")
    @allure.title("Longest alias wins when a shorter alias is a subsequence")
    def test_longest_first(self):
        ambiguous = VisibleEntity(kind="npc", id="npc-1", names=["Tony", "armed man", "Tony the armed man"])
        html = "<p>Tony the armed man approaches.</p>"
        wrapped = wrap_entities(html, [ambiguous], "English")
        assert wrapped.count('data-id="npc-1"') == 1
        assert "Tony the armed man</span>" in wrapped

    @allure.story("HTML safety")
    @allure.title("Matches inside tag attributes are never rewritten")
    def test_no_rewrite_inside_tags(self):
        entity = VisibleEntity(kind="poi", id="poi-x", names=["bar"])
        html = '<p class="bar">The bar is empty.</p>'
        wrapped = wrap_entities(html, [entity], "English")
        # The class attribute must survive unchanged; the word "bar" inside <p> text is wrapped.
        assert 'class="bar"' in wrapped
        assert 'data-id="poi-x">bar</span>' in wrapped

    @allure.story("Russian")
    @allure.title("A Russian alias matches every grammatical case via lemmatization")
    def test_russian_inflections(self):
        case_forms = [
            "вооружённый мужчина стоит у двери",
            "ты видишь вооружённого мужчину",
            "ты подходишь к вооружённому мужчине",
            "ты говоришь с вооружённым мужчиной",
            "ты вспоминаешь о вооружённом мужчине",
        ]
        for form in case_forms:
            html = f"<p>{form}.</p>"
            wrapped = wrap_entities(html, [_NPC_RU], "Russian")
            assert 'data-id="npc-1"' in wrapped, f"no match in case form: {form}"

    @allure.story("Empty inputs")
    @allure.title("Empty html returns empty, empty entity list returns the html unchanged")
    def test_empty_inputs(self):
        assert wrap_entities("", [_NPC], "English") == ""
        assert wrap_entities("<p>hi</p>", [], "English") == "<p>hi</p>"

    @allure.story("POI alias")
    @allure.title("A point of interest has one tap even when repeated by another alias")
    def test_poi_aliases(self):
        html = "<p>A fireplace crackles; the hearth is warm.</p>"
        wrapped = wrap_entities(html, [_POI], "English")
        assert wrapped.count('data-id="poi-1"') == 1

    @allure.story("Short forms")
    @allure.title("A long NPC descriptor also matches its head phrase and bare noun")
    def test_russian_short_forms_wrap(self):
        npc = VisibleEntity(kind="npc", id="npc-1", names=["Плечистый мужчина с обветренным лицом"])
        html = "<p>Ты подходишь к плечистому мужчине. Мужчина кивает.</p>"
        wrapped = wrap_entities(html, [npc], "Russian")
        assert '<span class="poi" data-kind="npc" data-id="npc-1">плечистому мужчине</span>' in wrapped
        assert wrapped.count('data-id="npc-1"') == 1

    @allure.story("Short forms")
    @allure.title("Prefer the public name from a role over a long description, without linking an ambiguous name")
    def test_public_name_in_role(self):
        woman = VisibleEntity(
            kind="npc", id="anna", names=["плотная женщина в белом переднике", "буфетчица Анна Петровна за стойкой"]
        )
        text = "<p>Плотная женщина в белом переднике кивает. Это <em>Анна Петровна</em>.</p>"
        wrapped = wrap_entities(text, [woman], "Russian")
        assert 'data-id="anna">Анна Петровна</span>' in wrapped
        assert wrapped.count("data-id=") == 1
        other = VisibleEntity(kind="npc", id="other", names=["соседка Анна Петровна"])
        assert ">Анна Петровна</span>" not in wrap_entities(text, [woman, other], "Russian")

    @allure.story("Short forms")
    @allure.title("A place or employer in a descriptor does not become an alias for the person")
    @pytest.mark.parametrize(
        ("language", "description", "prose", "person"),
        [
            (
                "Russian",
                "женщина из Нижнего Новгорода",
                "Женщина кивает. Она приехала из Нижнего Новгорода.",
                "Женщина",
            ),
            ("English", "a trader from New York", "The trader nods. She came from New York.", "trader"),
            ("English", "a clerk at Western Union", "The clerk waves. Western Union is open.", "clerk"),
        ],
    )
    def test_place_in_descriptor(self, language: str, description: str, prose: str, person: str) -> None:
        npc = VisibleEntity(kind="npc", id="local", names=[description])
        wrapped = wrap_entities(f"<p>{prose}</p>", [npc], language)
        assert f'data-id="local">{person}</span>' in wrapped
        assert wrapped.count("data-id=") == 1

    @allure.story("POI alias")
    @allure.title("Keep prose readable and leave the closing objects and people actionable")
    def test_sparse_actions(self):
        places = [VisibleEntity(kind="poi", id=word, names=[word]) for word in ("свод", "лампа", "газета", "буфет")]
        html = "<p>Свод. Лампа. Свод.</p><p>Газета и буфет.</p>"
        wrapped = wrap_entities(html, places, "Russian")
        assert wrapped.count('data-kind="poi"') == 2
        assert ">Газета</span>" in wrapped and ">буфет</span>" in wrapped

    @allure.story("Short forms")
    @allure.title("{reason} yields no entity wrap")
    @pytest.mark.parametrize(
        ("reason", "entity", "html", "language"),
        [
            pytest.param(
                "A descriptor whose head has no noun",
                VisibleEntity(kind="npc", id="npc-1", names=["Высокий, худощавый мужчина"]),
                "<p>Высокая башня видна за воротами.</p>",
                "Russian",
                id="adjective_only_head",
            ),
            pytest.param(
                "A POI alias matched only in full",
                VisibleEntity(kind="poi", id="poi-1", names=["old well with a bucket"]),
                "<p>The old well is dry.</p>",
                "English",
                id="poi_has_no_short_forms",
            ),
        ],
    )
    def test_short_form_does_not_wrap(self, reason, entity, html, language):
        assert "data-id=" not in wrap_entities(html, [entity], language)

    @allure.story("Short forms")
    @allure.title("A short form shared by two NPCs wraps neither")
    def test_ambiguous_short_form_does_not_wrap(self):
        armed = VisibleEntity(kind="npc", id="npc-1", names=["вооружённый мужчина"])
        old = VisibleEntity(kind="npc", id="npc-2", names=["старый мужчина у окна"])
        html = "<p>Мужчина стоит у двери. Старый мужчина молчит.</p>"
        wrapped = wrap_entities(html, [armed, old], "Russian")
        assert wrapped.count("data-id=") == 1
        assert 'data-id="npc-2">Старый мужчина</span>' in wrapped

    @allure.story("Short forms")
    @allure.title("A short form never shadows another entity's own alias")
    def test_short_form_yields_to_explicit_alias(self):
        npc = VisibleEntity(kind="npc", id="npc-1", names=["a sailor with a lantern"])
        lantern = VisibleEntity(kind="npc", id="npc-2", names=["sailor"])
        wrapped = wrap_entities("<p>The sailor waves.</p>", [npc, lantern], "English")
        assert 'data-id="npc-2">sailor</span>' in wrapped

    @allure.story("Short forms")
    @allure.title("A short form found inside another NPC's descriptor wraps neither")
    def test_short_form_inside_other_alias_does_not_wrap(self):
        clerk = VisibleEntity(kind="npc", id="npc-1", names=["Сухой писарь в потёртом тулупе"])
        woman = VisibleEntity(kind="npc", id="npc-2", names=["Потёртый тулуп и спутанный платок"])
        html = "<p>Писарь кутается в потёртый тулуп.</p>"
        wrapped = wrap_entities(html, [clerk, woman], "Russian")
        assert 'data-id="npc-2"' not in wrapped
        assert 'data-id="npc-1">Писарь</span>' in wrapped

    @allure.story("Multiple entities")
    @allure.title("When two entities share an alias the longest-first sort breaks the tie deterministically")
    def test_shared_alias_across_entities_is_deterministic(self):
        first = VisibleEntity(kind="npc", id="npc-first", names=["captain"])
        second = VisibleEntity(kind="npc", id="npc-second", names=["captain"])
        html = "<p>The captain waits.</p>"
        wrapped = wrap_entities(html, [first, second], "English")
        # Registration order wins when alias lengths tie (sort is stable).
        assert 'data-id="npc-first"' in wrapped
        assert 'data-id="npc-second"' not in wrapped

    @allure.story("Token cache")
    @allure.title("Passing a shared token_cache across two calls preserves correctness and fills the cache")
    def test_shared_token_cache_reused_across_calls(self):
        cache: dict[str, str] = {}
        entity = VisibleEntity(kind="npc", id="npc-1", names=["вооружённый мужчина"])
        first = wrap_entities("<p>вооружённого мужчину видно.</p>", [entity], "Russian", cache)
        cache_size_after_first = len(cache)
        second = wrap_entities("<p>вооружённого мужчину видно снова.</p>", [entity], "Russian", cache)
        assert 'data-id="npc-1"' in first
        assert 'data-id="npc-1"' in second
        # Russian tokens carry into the shared cache; the repeated call does
        # not clear nor mis-cache entries.
        assert len(cache) >= cache_size_after_first


@allure.epic("Narrative Delivery")
@allure.feature("Markdown rendering")
@allure.story("HTML output")
class TestToHtml:
    @allure.title("Generic HTML renderer turns Markdown {markdown!r} into {html!r}")
    @pytest.mark.parametrize(
        ("markdown", "html"),
        [
            pytest.param("First.\n\nSecond.", "<p>First.</p>\n<p>Second.</p>", id="wraps_paragraphs"),
            pytest.param("**x** *y*", "<p><strong>x</strong> <em>y</em></p>", id="strong_and_em"),
            pytest.param("a < b", "<p>a &lt; b</p>", id="escapes_angle_brackets"),
            pytest.param("`<script>`", "<p><code>&lt;script&gt;</code></p>", id="escapes_inside_code"),
            pytest.param("`**not bold**`", "<p><code>**not bold**</code></p>", id="code_span_protects_markers"),
            pytest.param("", "", id="empty"),
            pytest.param("a **b c", "<p>a **b c</p>", id="unbalanced_bold_left_alone"),
        ],
    )
    def test_renders(self, markdown, html):
        assert to_html(markdown) == html
