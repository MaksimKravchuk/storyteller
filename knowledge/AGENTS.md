---
type: Component
title: Knowledge
description: NetworkX-backed world knowledge, rumors, hearsay, personal memories, and scoped query behavior.
resource: knowledge/
tags: [knowledge, graph, memory]
---

# Directory Instructions

Root `AGENTS.md` and `CLAUDE.md` remain authoritative. This file adds local
context for `knowledge/`.

# Boundary

`knowledge/` owns world facts, rumors, hearsay, scene summaries, and NPC-held
personal memories. Prompt text and agent decisions stay in
[cast](/cast/AGENTS.md); SQL rows stay in [db](/db/AGENTS.md).

# Contents

- `node.py` — `KnowledgeNode`, `KnowledgeScope`, `KnowledgeSource`,
  `CanonSource`, `EdgeType` (`WITNESSED`, `TOLD_BY`).
- `graph.py` — `KnowledgeGraph` over `nx.DiGraph` with a witness-memory index.
- `query.py` — `KnowledgeQueryEngine` plus its scope, education, location and
  hearsay-ownership filter predicates; salience+recency ranking.
- `memory.py` — `MemoryManager` (LLM summaries); `memory_dedup.py`,
  `memory_slots.py` (slots + the shared `write_event_memory` writer),
  `salience.py`, `charge.py` (emotional presets, shared
  `recency_factor`, decay).
- `rumor.py` — hearsay writes (`fan_out_hearsay`), shared `witnesses_at`,
  city-scope listener walk, CITY+ rumor spread; `memory_preservation.py` —
  departing-NPC preservation via the same hearsay primitives.
- `scene_state.py` — persistent object deltas per location;
  `scene_consolidation.py` — scene-end memory phases (per-NPC summary +
  significant events).

# Local Rules

- Preserve actor-root `WITNESSED` edges for personal memory.
- Preserve `TOLD_BY` edge metadata for recipient-owned hearsay.
- Keep graph nodes/edges compatible with [db](/db/AGENTS.md) round trips.
- This directory is in the mutation-testing scope; follow the root mutation
  guidance for release-sensitive changes. `memory.py` and
  `scene_consolidation.py` are LLM-driven and outside it.

# Patterns

- Use `salience.py` and `charge.py` presets at every `PERSONAL_EXPERIENCE`
  construction site instead of literals.
- Write hearsay only through `fan_out_hearsay(...)`; write witnessed events only
  through `MemoryManager.create_memory_from_event` or
  `memory_slots.write_event_memory(graph, MemoryEvent(...))`.
- Register NPCs with `register_actor_node` (no `data` payload) so they are
  edge endpoints but invisible to queries.
- Mutate edges via `add_edge` / `remove_node` so the witness index stays in
  sync.
- Read an NPC's own memories via `graph.personal_memories_for`, not by
  scanning `WITNESSED` edges.
- Decay is lazy and read-time, keyed off the passed game clock
  (`decayed_intensity`, `_memory_score`, both via `charge.recency_factor`).

# Anti-patterns

- Making `HEARSAY` with a `recipient_id` visible to other NPCs, or filtering
  admin queries without an NPC identity
  (`docs/decisions/0008-scope-npc-memory-ownership-and-actor-recall.md`;
  `tests/test_knowledge.py`).
- Reading an NPC's own memories through the scope-filtered query path for
  mood; use `personal_memories_for`
  (`docs/decisions/0011-deterministic-emotional-memory-subsystem.md`).
- Adding an EventManager decay hook or LLM-scored charge numbers (ADR-0011).
- Writing into `digraph` directly in production code; the witness index goes
  stale (`tests/test_knowledge.py` index tests).

# Related

- [Cast](/cast/AGENTS.md)
- [Models](/models/AGENTS.md)
- [DB converters](/db/converters/AGENTS.md)
- [Timeline](/timeline/AGENTS.md)
