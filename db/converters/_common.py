"""Shared column names and field coercion for DB converters.

UUID text coercion: several FK-like columns (``location_id``,
``parent_location_id``, ``owner_id``, ``subject_id``) remain ``Text``
rather than native UUID, while the domain models hold real ``uuid.UUID``
values after the KER-44 migration. asyncpg rejects raw UUID instances bound
to text columns, so converters must stringify on the way out.

Nested Pydantic values go out through :func:`model_to_row` /
:func:`models_to_rows` (``model_dump(mode="json")``) and come back through
:func:`row_to_model` (``model_validate``), so JSONB payloads stay JSON-safe.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, TypeVar
from uuid import UUID

from pydantic import BaseModel

COL_ID = "id"
COL_GAME_STATE_ID = "game_state_id"
COL_NAME = "name"
COL_LOCATION_ID = "location_id"
COL_INVENTORY = "inventory"
COL_APPEARANCE = "appearance"
COL_DESCRIPTION = "description"
COL_TAGS = "tags"
COL_NPCS_PRESENT = "npcs_present"
COL_POINTS_OF_INTEREST = "points_of_interest"
COL_OBJECT_STATES = "object_states"
COL_SCOPE = "scope"

_ModelT = TypeVar("_ModelT", bound=BaseModel)


def uuid_to_text(raw_id: UUID | str | None) -> str | None:
    """Return ``None`` for ``None``; otherwise the string form of *raw_id*."""
    if raw_id is None:
        return None
    return str(raw_id)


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
