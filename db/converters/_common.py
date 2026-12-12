"""Shared field coercion and declarative column mapping for DB converters.

Each converter names its columns explicitly as field-name tuples that map 1:1
onto same-named columns (:func:`entity_row` / :func:`entity_kwargs`), never a
whole-model dump: transient fields must never reach a row.

UUID text coercion: several FK-like columns (``location_id``,
``parent_location_id``, ``owner_id``, ``subject_id``) remain ``Text``
rather than native UUID, while the domain models hold real ``uuid.UUID``
values after the KER-44 migration. asyncpg rejects raw UUID instances bound
to text columns, so they go out through :func:`uuid_to_text`.

Nested Pydantic values go out through :func:`model_to_row` /
:func:`models_to_rows` (``model_dump(mode="json")``) and come back through
:func:`row_to_model` (``model_validate``), so JSONB payloads stay JSON-safe.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping
from typing import Any, TypeVar
from uuid import UUID

from pydantic import BaseModel

_ModelT = TypeVar("_ModelT", bound=BaseModel)
_Names = Iterable[str]


def uuid_to_text(raw_id: UUID | str | None) -> str | None:
    """Return ``None`` for ``None``; otherwise the string form of *raw_id*."""
    if raw_id is None:
        return None
    return str(raw_id)


def entity_row(model: Any, game_state_id: str, fields: _Names, text_ids: _Names = ()) -> dict[str, Any]:
    """Row keyed by ``id`` / ``game_state_id`` plus *fields* as-is and *text_ids* via :func:`uuid_to_text`."""
    row: dict[str, Any] = {"id": model.uuid, "game_state_id": game_state_id}
    for name in fields:
        row[name] = getattr(model, name)
    for text_id in text_ids:
        row[text_id] = uuid_to_text(getattr(model, text_id))
    return row


def entity_kwargs(row: Mapping[str, Any], *field_groups: _Names) -> dict[str, Any]:
    """Model kwargs from *row*: ``uuid`` from ``id`` plus every same-named field in *field_groups*."""
    kwargs = {"uuid": row["id"]}
    for fields in field_groups:
        kwargs.update((name, row[name]) for name in fields)
    return kwargs


def model_to_row(model: BaseModel | None) -> dict[str, Any] | None:
    """Dump a nested model to a JSONB-safe dict; ``None`` stays ``None``."""
    if model is None:
        return None
    return model.model_dump(mode="json")


def models_to_rows(models: Iterable[BaseModel]) -> list[dict[str, Any]]:
    """Dump a sequence of nested models to JSONB-safe dicts."""
    return [model.model_dump(mode="json") for model in models]


def row_to_model(model_cls: type[_ModelT], payload: dict | None) -> _ModelT | None:
    """Validate a JSONB payload into *model_cls*; empty or missing payloads give ``None``."""
    if not payload:
        return None
    return model_cls.model_validate(payload)
