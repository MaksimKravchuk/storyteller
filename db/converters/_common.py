"""Shared field coercion and declarative column mapping for DB converters.

Each converter names its columns explicitly as field-name tuples that map 1:1
onto same-named columns (:func:`entity_row` / :func:`entity_kwargs`), never a
whole-model dump: transient fields must never reach a row.

Several FK-like columns (``location_id``, ``parent_location_id``, ``owner_id``, ``subject_id``)
are ``Text``, not native UUID, and asyncpg rejects raw UUID instances bound to them, so they go
out through :func:`uuid_to_text`.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any, TypeVar
from uuid import UUID

from pydantic import BaseModel

from models.base_model import StorytellerBase

_ModelT = TypeVar("_ModelT", bound=BaseModel)
_Names = Iterable[str]


def uuid_to_text(raw_id: UUID | None) -> str | None:
    return None if raw_id is None else str(raw_id)


def entity_row(model: StorytellerBase, game_state_id: str, fields: _Names, text_ids: _Names = ()) -> dict[str, Any]:
    """Row keyed by ``id`` / ``game_state_id`` plus *fields* as-is and *text_ids* via :func:`uuid_to_text`."""
    return {
        "id": model.uuid,
        "game_state_id": game_state_id,
        **{name: getattr(model, name) for name in fields},
        **{name: uuid_to_text(getattr(model, name)) for name in text_ids},
    }


def entity_kwargs(row: Mapping[str, Any], fields: _Names) -> dict[str, Any]:
    """Model kwargs from *row*: ``uuid`` from ``id`` plus every same-named field in *fields*."""
    return {"uuid": row["id"], **{name: row[name] for name in fields}}


def model_to_row(model: BaseModel | None) -> dict[str, Any] | None:
    """Dump a nested model to a JSONB-safe dict; ``None`` stays ``None``."""
    return None if model is None else model.model_dump(mode="json")


def models_to_rows(models: Iterable[BaseModel]) -> list[dict[str, Any]]:
    """Dump a sequence of nested models to JSONB-safe dicts."""
    return [model.model_dump(mode="json") for model in models]


def row_to_model(model_cls: type[_ModelT], payload: dict[str, Any] | None) -> _ModelT | None:
    """Validate a JSONB payload into *model_cls*; empty or missing payloads give ``None``."""
    return model_cls.model_validate(payload) if payload else None
