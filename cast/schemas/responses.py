"""LLM JSON response schemas for the Scene Builder, Data Miner, Item Generator, Dramaturge and anachronism classifier.

Class docstrings and field descriptions are LLM-facing: they ship in the
strict structured-output JSON Schema, so edit them as prompt text.
"""

from __future__ import annotations

from typing import Any, NamedTuple

from pydantic import BaseModel, ConfigDict, Field, field_validator


class PointOfInterestResponse(BaseModel):
    """Head-noun aliases the LLM may carry for a point of interest.

    The union branch exists so scene-response JSON can carry
    ``{"names": [...]}`` dicts alongside bare strings. A free-form
    ``dict[str, Any]`` branch would emit a JSON-Schema ``type: object``
    with unconstrained ``additionalProperties`` — strict mode rejects
    that because ``_StrictSchemaNormalizer`` can only clamp nodes that
    expose explicit ``properties``.
    """

    names: list[str] = Field(default_factory=list)


class SceneResponse(BaseModel):
    """Typed view of the Scene Builder LLM response.

    ``npcs_present`` entries are raw role strings. ``points_of_interest``
    entries are either bare strings (legacy) or :class:`PointOfInterestResponse`
    values carrying head-noun aliases. Coercion to ``SceneNPC`` /
    ``PointOfInterest`` happens in the SceneBuilder.
    """

    location_id: str = "unknown"
    location_name: str = ""
    description: str = ""
    npcs_present: list[str] = Field(default_factory=list)
    points_of_interest: list[str | PointOfInterestResponse] = Field(default_factory=list)
    ambient_description: str = ""
    time_of_day: str | None = None


# Fields that the original ``cast/data_miner.py`` code coerces with ``... or []``
# because the LLM sometimes returns JSON ``null`` for empty collections.
_NULLABLE_LIST_FIELDS = (
    "key_persons",
    "key_events",
    "locations",
    "traditions",
    "technologies",
)


class SettingPerson(BaseModel):
    """Historical person the Data Miner surfaces for the setting."""

    name: str = ""
    role: str = ""
    description: str = ""


class SettingEvent(BaseModel):
    """Historical event the Data Miner surfaces for the setting."""

    name: str = ""
    date: str = ""
    description: str = ""


class SettingLocation(BaseModel):
    """Notable place the Data Miner surfaces for the setting."""

    name: str = ""
    type: str = ""
    description: str = ""


class SearchTermsResponse(BaseModel):
    """Typed view of the Data Miner search-term extraction response."""

    search_terms: list[str] = Field(default_factory=list)


class SettingResponse(BaseModel):
    """Typed view of the Data Miner synthesised-setting response.

    The three nested lists use typed sub-models rather than
    ``list[dict[str, str]]`` so the emitted JSON Schema has concrete
    ``properties`` on every object node — without that, OpenAI strict
    mode rejects the schema because free-form-dict objects carry
    ``additionalProperties: {...}`` instead of ``false``.
    """

    name: str = "Unknown"
    time_period: str = ""
    region: str = ""
    summary: str = ""
    key_persons: list[SettingPerson] = Field(default_factory=list)
    key_events: list[SettingEvent] = Field(default_factory=list)
    locations: list[SettingLocation] = Field(default_factory=list)
    traditions: list[str] = Field(default_factory=list)
    technologies: list[str] = Field(default_factory=list)
    social_structure: str = ""

    @field_validator(*_NULLABLE_LIST_FIELDS, mode="before")
    @classmethod
    def _none_to_empty(cls, raw_value: Any) -> Any:
        """Coerce JSON ``null`` into an empty list for the list-valued fields."""
        if raw_value is None:
            return []
        return raw_value


class ItemListResponse(BaseModel):
    """Typed view of the batch-expansion Item Generator response.

    Mirrors ``cast/item_generator.py::_expand_inventory`` which reads
    ``response.get("items", [])``. The schema field is named
    ``expanded`` to avoid shadowing ``dict.items``; the LLM still
    emits the JSON key ``items``, routed here via ``alias``.
    """

    model_config = ConfigDict(populate_by_name=True)

    expanded: list[str] = Field(default_factory=list, alias="items")


class ItemExamineResponse(BaseModel):
    """Typed view of the single-item examination response.

    Mirrors ``cast/item_generator.py::_examine_item`` which reads
    ``response.get("description", item_name)``. The schema default is
    the empty string; the caller still falls back to the item name
    when the LLM omits the description.
    """

    description: str = ""


class ObjectInteractionResponse(BaseModel):
    """Typed view of the object-interaction response (KER-13).

    ``narration`` is the short physical description of what the player
    did to the object — handed to the Narrator as part of the turn
    raw material. ``delta`` is the persistent state change that lives
    on as a ``scene_state``-tagged :class:`knowledge.node.KnowledgeNode`
    so future visits to the same location reflect the change.

    Both fields default to the empty string; the caller treats an
    empty ``delta`` as "no persistent change" and skips the graph
    write in that case.
    """

    narration: str = ""
    delta: str = ""


class ObjectInteractionResult(NamedTuple):
    """Bundled outputs of :func:`cast.director_object_interaction.apply_object_interactions`.

    ``narrations`` are the short physical descriptions routed into
    ``TurnOutputs.object_interactions`` so the Narrator inlines them
    with the scene. ``deltas`` are the parallel list of persistent
    state-change strings the ItemGenerator produced; they are already
    written to the knowledge graph, but the caller keeps them in memory
    so the KER-18 witness broadcast can quote the delta in its prompt
    description without re-running the LLM.

    Both lists are aligned with ``object_targets`` — entry *i* is the
    result for target *i* — so the caller can ``zip`` them with the
    original target names.
    """

    narrations: list[str]
    deltas: list[str]


class DramaturgeResponse(BaseModel):
    """Typed view of the Dramaturge review response.

    The prompt asks the LLM to copy ``corrected_narration`` through
    verbatim when nothing contradicts — so in the happy path the field
    carries a full narration string. ``Dramaturge.act`` treats an empty
    string as a bug signal and falls back to the raw narration, logging
    a warning.

    ``contradictions`` carries short human-readable descriptions of each
    fix applied, strictly for logging and tests. The player never sees
    this list.

    ``unknown_entities`` carries bare Wikipedia titles for any person,
    place, or item the LLM flagged as missing from the historical canon.
    They are fed to ``DataMiner.ensure_fact`` so future turns have the
    fact on hand. Escalation is best-effort — failures never break the
    current turn.
    """

    corrected_narration: str = ""
    contradictions: list[str] = Field(default_factory=list)
    unknown_entities: list[str] = Field(default_factory=list)


class AnachronismAssessment(BaseModel):
    """Typed classifier output for a player action seen through a setting worldview."""

    strangeness_score: int = Field(
        default=0,
        ge=0,
        le=10,
        description="How strange the setting's inhabitants perceive the action or concepts, from 0 to 10.",
    )
    unfamiliar_concepts: list[str] = Field(
        default_factory=list,
        description="Canonical concept identifiers unfamiliar to the setting, empty when none apply.",
    )
    perceived_rewrite: str = Field(
        default="",
        description="How inhabitants would describe the action using their own worldview, empty if unnecessary.",
    )
