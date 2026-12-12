---
type: Component
title: DB Converters
description: Domain-to-ORM conversion helpers for persisted Storyteller state.
resource: db/converters/
tags: [db, converters, persistence]
---

# Directory Instructions

Root `AGENTS.md` and `CLAUDE.md` remain authoritative. This file adds local
context for `db/converters/`.

# Boundary

`db/converters/` translates between domain models and database rows. It holds
pure functions only: no session, no SQL, no I/O. Saving and loading belong to
[db](/db/AGENTS.md).

# Contents

- `<type>_to_row` / `row_to_<type>` pairs: `world.py` (setting, player,
  location, scene, game event, and the `WorldState` JSONB blob),
  `knowledge.py` (nodes and edges), `npc.py`.
- `_common.py` — the declarative column helpers `entity_row` /
  `entity_kwargs`, `uuid_to_text` for UUID fields bound to `Text` columns,
  and the nested Pydantic helpers `model_to_row` / `models_to_rows` /
  `row_to_model`.
- `npc.py` also owns the typed relationship list ↔ JSONB conversion,
  including the legacy dict upcast (`row_to_relationships`).

# Local Rules

- Treat converter edits as persistence-contract changes.
- Add tests that prove values survive save/load through [db](/db/AGENTS.md).
- Preserve knowledge graph edge metadata and actor-root edges.
- This directory is in the mutation-testing scope (ADR-0005).
- A new model field needs both directions here, the column in
  `db/tables.py`, and an [Alembic](/alembic/AGENTS.md) revision.

# Patterns

- Round-trip test every new field in `tests/test_db_converters.py`
  (domain → row → domain, no DB needed).
- Columns that map 1:1 onto a same-named field go in the module's field
  tuple (`_FIELDS`, `_SETTING_FIELDS`, ...): `entity_row` writes them (plus
  `id` / `game_state_id`, and UUID text columns via `uuid_to_text`),
  `entity_kwargs` reads them back. Renamed or reshaped columns are spelled
  out next to the call.
- Read newer columns leniently so older rows still load: absent
  `knowledge._NEWER_COLUMNS` fall back to the `KnowledgeNode` defaults;
  `row.get("values_vector") or {}` in `npc.row_to_npc`.
- Nested Pydantic values go out via `model_to_row` / `models_to_rows`
  (`model_dump(mode="json")`) and come back via `row_to_model`
  (`model_validate`; empty payload → `None`), all in `_common.py`.
- Row dicts list their columns explicitly (field tuples), never a whole-model dump: column
  names differ from field names (`content`/`text`, `locations_data`/
  `locations`), and transient fields (`NPCCard.emotional_mood_floor`,
  `Scene.place_name`, `PlayerState.origin_era`) must never reach a row.
- Edge metadata is made JSONB-safe recursively by
  `knowledge.edge_metadata_to_json` (UUID → str, Enum → value).
- Legacy payload shapes are upcast on read, not migrated in place
  (`row_to_relationships` in `npc.py`, bare-UUID scene NPCs in
  `world.row_to_scene`).

# Anti-patterns

- Do not bind raw `uuid.UUID` to `Text` columns (`location_id`, `owner_id`,
  `subject_id`); asyncpg rejects them. Wrap with `uuid_to_text`.
- Do not filter edge metadata on save; ADR-0008 tests in
  `tests/db/test_repo_loader.py` check told-by and actor-root edges survive
  reload.
- Do not repeat a column-name literal across converters; add it to the
  module's field tuple (WPS flags overused string literals).

# Related

- [Models](/models/AGENTS.md)
- [Knowledge](/knowledge/AGENTS.md)
- [Alembic](/alembic/AGENTS.md)
