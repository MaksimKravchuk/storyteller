"""Locale-aware connector strings used by the Narrator agent.

The Narrator assembles a list of "raw material" bullets (``Scene:``,
``Atmosphere:``, ``People visible:``, ``Meanwhile, <name>:`` and so
on) that are fed as the user message to the LLM. Historically these
labels were English-only, so even when the Narrator system prompt
instructed the model to "write all your output in Russian" the raw
material itself was still English — which degrades the quality of the
generated narration.

:class:`NarratorLabels` bundles every such connector string for one
locale. :func:`get_narrator_labels` returns the bundle for the
player's chosen language, with a graceful fallback to English for
unsupported locales.

The module also renders the label-driven raw-material lines:

* WAIT turns (KER-20) — :func:`format_wait_context_bullets` and
  :func:`append_wait_parts` (stub line when no :class:`WaitContext`).
* Alias lists — POIs and scene NPCs expose multiple acceptable surface
  forms (``"primary (aka: alt1, alt2)"``) so the Narrator can alternate
  synonyms. For NPCs the alias list is also a *gate*: an unintroduced
  NPC collapses to the short descriptor, so a proper name never reaches
  the prompt before the player learns it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
from uuid import UUID

from loguru import logger

from cast.schemas.turn_outputs import TurnOutputs, WaitContext
from prompts.locales import Locale, make_locale_lookup


@dataclass(frozen=True)
class NarratorLabels:
    """Connector words rendered into the Narrator's raw-material block.

    Every field is a *format string* — some embed a single ``{0}``
    placeholder so the call site can inject dynamic content (NPC name,
    object description, etc.) while keeping the label itself localised.
    """

    # Scene block
    scene: str
    atmosphere: str
    people_visible: str
    notable_things: str
    prior_damage: str
    # Per-turn bullets
    says: str  # "{name} says: {text}"
    new_person: str  # "New person appears: {desc}"
    item_examined: str  # "Item examined: {desc}"
    object_interaction: str  # "Object interaction: {desc}"
    someone_departs: str  # "Someone departs: {line}"
    meanwhile: str  # "Meanwhile, {name}: {action}"
    # Scene history preamble
    scene_history_heading: str
    scene_history_player_line: str  # "- Player: {action} → {summary}"
    # Wait bullets
    waits_and_observes: str  # stub fallback
    cannot_act: str  # "The player cannot act — they are {reason}."
    waits_for_hours: str  # "The player waits for roughly {hours:.1f} hours."
    ongoing_thread: str  # "Ongoing thread: {desc}"
    on_shift_nearby: str  # "On shift nearby: {label}"
    stirring_background: str  # "Stirring in the background: {line}"
    # Wait context bullets (rendered into narrate.wait_context template)
    wait_bullet_thread: str  # "- thread: {desc}"
    wait_bullet_on_shift: str  # "- on shift: {label}"
    wait_bullet_stirring: str  # "- stirring: {line}"
    # No-material placeholder
    no_scene_data: str
    # Gate-safe descriptor used when an NPC referenced by a turn entry
    # cannot be resolved against ``game_state.npcs`` — the resolver
    # falls back to this neutral label instead of the canonical
    # ``npc.name`` so a stale/orphaned uuid never leaks the proper
    # name into the Narrator prompt.
    unknown_someone: str


_ENGLISH = NarratorLabels(
    scene="Scene: {0}",
    atmosphere="Atmosphere: {0}",
    people_visible="People visible: {0}",
    notable_things="Notable things: {0}",
    prior_damage="Prior damage:\n{0}",
    says="{0} says: {1}",
    new_person="New person appears: {0}",
    item_examined="Item examined: {0}",
    object_interaction="Object interaction: {0}",
    someone_departs="Someone departs: {0}",
    meanwhile="Meanwhile, {0}: {1}",
    scene_history_heading="What happened earlier in this scene:\n{0}",
    scene_history_player_line="- Player: {0} → {1}",
    waits_and_observes="The player waits and observes the surroundings.",
    cannot_act="The player cannot act — they are {0}.",
    waits_for_hours="The player waits for roughly {0:.1f} hours.",
    ongoing_thread="Ongoing thread: {0}",
    on_shift_nearby="On shift nearby: {0}",
    stirring_background="Stirring in the background: {0}",
    wait_bullet_thread="- thread: {0}",
    wait_bullet_on_shift="- on shift: {0}",
    wait_bullet_stirring="- stirring: {0}",
    no_scene_data="No specific scene data.",
    unknown_someone="someone",
)


_RUSSIAN = NarratorLabels(
    scene="Сцена: {0}",
    atmosphere="Атмосфера: {0}",
    people_visible="Видимые люди: {0}",
    notable_things="Заметные предметы: {0}",
    prior_damage="Прежние повреждения:\n{0}",
    says="{0} говорит: {1}",
    new_person="Появляется новый человек: {0}",
    item_examined="Осмотренный предмет: {0}",
    object_interaction="Взаимодействие с объектом: {0}",
    someone_departs="Кто-то уходит: {0}",
    meanwhile="Тем временем {0}: {1}",
    scene_history_heading="Что произошло раньше в этой сцене:\n{0}",
    scene_history_player_line="- Игрок: {0} → {1}",
    waits_and_observes="Игрок ждёт и наблюдает за происходящим.",
    cannot_act="Игрок не может действовать — он {0}.",
    waits_for_hours="Игрок ждёт примерно {0:.1f} ч.",
    ongoing_thread="Текущая линия: {0}",
    on_shift_nearby="На дежурстве рядом: {0}",
    stirring_background="Движение на заднем плане: {0}",
    wait_bullet_thread="- линия: {0}",
    wait_bullet_on_shift="- на дежурстве: {0}",
    wait_bullet_stirring="- движение: {0}",
    no_scene_data="Особых данных по сцене нет.",
    unknown_someone="кто-то",
)


get_narrator_labels = make_locale_lookup(
    {
        Locale.ENGLISH: _ENGLISH,
        Locale.RUSSIAN: _RUSSIAN,
    }
)


def format_wait_line(wait_reason: str | None, labels: NarratorLabels) -> str:
    """Render a single raw-parts line describing the player's wait state.

    The *labels* parameter carries the locale-appropriate phrasings.
    """
    if (wait_reason or "") in ("", "voluntary"):
        return labels.waits_and_observes
    return labels.cannot_act.format(wait_reason)


def _wait_context_lines(ctx: WaitContext, thread: str, on_shift: str, stirring: str) -> list[str]:
    """Render threads, on-shift NPCs and imminent events through the given templates, in that order."""
    return [
        *(thread.format(active.description) for active in ctx.active_threads),
        *(on_shift.format(npc_label) for npc_label in ctx.on_shift_npcs),
        *(stirring.format(event_line) for event_line in ctx.imminent_events),
    ]


def format_wait_context_bullets(ctx: WaitContext, labels: NarratorLabels) -> list[str]:
    """Render a :class:`WaitContext` as localised bullet lines."""
    return _wait_context_lines(
        ctx,
        labels.wait_bullet_thread,
        labels.wait_bullet_on_shift,
        labels.wait_bullet_stirring,
    )


def append_wait_parts(raw_parts: list[str], input_data: TurnOutputs, labels: NarratorLabels) -> None:
    """Render the rich wait-context material when present, else the stub line.

    When :class:`cast.director_execution.PlanExecutor` attaches a
    :class:`WaitContext` (KER-20) the Narrator surfaces active
    threads, on-shift NPCs and imminent events so the raw material
    never bottoms out at the "no data" placeholder. When the field is
    ``None`` (forced-wait fallback, pre-chronicler turns) we keep the
    stub-line shape so existing tests still pass.
    """
    ctx = input_data.wait_context
    if ctx is None:
        raw_parts.append(format_wait_line(input_data.wait_reason, labels))
        return
    raw_parts.append(labels.waits_for_hours.format(ctx.hours_waited))
    raw_parts.extend(
        _wait_context_lines(ctx, labels.ongoing_thread, labels.on_shift_nearby, labels.stirring_background),
    )


_AKA_SEPARATOR = ", "


def _join_extras(extras: list[str]) -> str:
    """Join the non-primary alias entries with the canonical separator."""
    return _AKA_SEPARATOR.join(extras)


def format_aka_label(aliases: list[str]) -> str:
    """Render a non-empty alias list as ``primary (aka: alt1, alt2)``.

    A single-alias list collapses to the bare primary so the Narrator
    sees no spurious ``(aka: …)`` suffix when there is nothing to
    alternate with.
    """
    primary = aliases[0]
    extras = aliases[1:]
    if not extras:
        return primary
    return "{0} (aka: {1})".format(primary, _join_extras(extras))


def format_poi_aliases(poi: Any) -> str:
    """Render a POI as ``primary (aka: alias1, alias2)``.

    POIs with a single name render just that name.
    """
    return format_aka_label(list(poi.names))


def format_scene_npc_label(snpc: Any, game_state: Any) -> str:
    """Render a ``SceneNPC`` label, gating proper names on ``known_npcs``.

    Introduced NPCs render as ``Name (Occupation) (aka: Name, the <occupation>)``
    so the Narrator can alternate between synonyms. NPCs the player
    has not been introduced to render as their ``short_descriptor`` if
    the card carries one, else the scene-side ``role`` tag. A ``uuid``
    set on the ``SceneNPC`` that is missing from ``game_state.npcs``
    is a broken invariant the NPC Ticker is supposed to prevent —
    surfaced as a warning so operators can trace the divergence while
    the player-facing fallback keeps rendering.
    """
    if snpc.uuid is not None:
        npc = game_state.npcs.get(snpc.uuid)
        if npc is not None:
            return format_aka_label(npc.known_names_for_player(game_state, snpc.role))
        logger.warning(
            "narrator_labels.format_scene_npc_label: scene uuid={0} role={1} missing from game_state.npcs",
            snpc.uuid,
            snpc.role,
        )
    return snpc.role


def resolve_dialogue_npc_label(
    npc_uuid: UUID | None,
    fallback_name: str,
    game_state: Any,
    *,
    unknown_descriptor: str,
) -> str:
    """Render a dialogue/npc-turn speaker label, gated on ``known_npcs``.

    Mirrors :func:`format_poi_aliases` for NPCs. The full alias list
    from :meth:`NPCCard.known_names_for_player` is exposed so the
    Narrator can alternate between synonyms — and, for unintroduced
    NPCs, the list collapses to the short descriptor so a proper name
    never reaches the prompt.

    Two failure modes are deliberately distinct:

    * ``npc_uuid is None`` — the entry has no GameState backing
      (deterministic benchmark/unit fixture). Falls back to
      ``fallback_name`` because the canonical name *is* the only name
      a fixture has, and there is no ``known_npcs`` set to gate against.
    * ``npc_uuid`` set but missing from ``game_state.npcs`` — a
      production producer bug (stale uuid from an in-flight scene
      rebuild). Returns the gate-safe ``unknown_descriptor`` rather
      than ``fallback_name`` so the resolver itself never leaks the
      canonical proper name that the gate exists to suppress. A
      warning surfaces the invariant break for operators.
    """
    if npc_uuid is None:
        return fallback_name
    npc = game_state.npcs.get(npc_uuid)
    if npc is None:
        logger.warning(
            "narrator_labels.resolve_dialogue_npc_label: uuid={0} missing from game_state.npcs",
            npc_uuid,
        )
        return unknown_descriptor
    return format_aka_label(npc.known_names_for_player(game_state, fallback_name))
