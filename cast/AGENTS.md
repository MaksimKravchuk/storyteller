---
type: Component
title: Cast
description: Performer agents and turn orchestration code for Storyteller's theater runtime.
resource: cast/
tags: [cast, agents, runtime]
---

# Directory Instructions

Root `AGENTS.md` and `CLAUDE.md` remain authoritative. This file adds local
context for `cast/`.

# Boundary

`cast/` owns the Director and performer agents. Performer agents use the
`BasePerformer` pattern for LLM calls, structured JSON, context passing, and
call-chain logging. Prompt text belongs in `prompts/`, provider wire details in
`llm/`, and persistence in `db/`; `cast/` only consumes them.

# Contents

`cast/` is a strict five-layer DAG; a layer imports only layers above it in
this list (`schemas → scene → npc → performers → director`).

- `schemas/` — typed response payloads (incl. `witness.py`
  `WitnessedAggression`); see its own AGENTS.md.
- `scene/` (layer 1) — `log.py` (append API, significance, scene-swap
  consolidation), `place.py`, `residents.py`, `schedule.py` (occupation
  schedules: `get_schedule_for`, `is_on_shift`), `visible_entities.py`,
  `player_context.py`, `wait_detection.py`; locale table
  `player_gesture_phrases.py`.
- `npc/` (layer 2) — deterministic NPC rules and autonomy: `dice.py`,
  `emotional_memory.py` (mood + relationship drift), `hostility.py` (incl.
  `apply_aggressive_turn`), `known_npcs.py`, `common.py` (`find_npc_by_name`,
  `co_located_witness_ids`, `is_guard_occupation`, target-UUID resolvers),
  `ticker.py`, `turn.py`, `background_tick.py` (off-scene resolvers),
  `opportunity.py` (opportunity clauses + turn gate), `goals.py` (active /
  tactical / social goal state), `goal_resolution.py` (aftermath + Chronicler
  goal drafts), `combat.py` (contest outcome + combat memory), and
  `social_events.py` (social consequences + memory).
- `performers/` (layer 3) — `base.py` (`BasePerformer`: `set_context`,
  `_send`, `_send_json` (strict schema first, prompt fallback), `_send_tool`),
  `actor.py`, `actor_config.py`,
  `actor_memory.py`, `narrator.py` (also per-NPC dialogue dedup),
  `scene_builder.py`, `npc_generator.py` (also goal emission),
  `data_miner.py`, `world_chronicler.py`, `item_generator.py` (`batch` and
  `examine` only), `world_reactor.py` (`WorldReactor`: physical outcome of an
  INTERACT on a scene object), `anachronism.py` (Director-side assess); locale
  table `narrator_labels.py` (also name-gated NPC labels).
- `director/` (layer 4) — `director.py` (`Director`, `perform_turn`) runs the
  turn cycle `Decide → SceneEntry | InSceneTurn → Narrator → Reflect`:
  `stage.py` (`Stage` deps bundle, `Performers`, `Turn`), `decide.py`
  (moderation + router + anachronism in one parallel round trip, then the
  sync time tick and `is_scene_entry_turn`), `scene_entry.py` (build/pin the
  scene, retire the outgoing one, materialise only new NPCs; no Actor, NPC
  turn or World Reactor), `in_scene.py` (World Reactor, examination, addressed
  Actors, bystander NPC turns, ticker; never Scene Builder or NPC Generator),
  `reflect.py` (after narration: outgoing-scene
  consolidation + World Chronicler, concurrently, best-effort),
  `world_effects.py` (`apply_world_effects`), plus `routing.py` (also the
  verb tool definitions), `dialogue.py`, `events.py` (scheduling drafts,
  remote events as memories), `context.py` (Director prompt vars + turn logs),
  `retaliation.py`. `witness.py` owns witnessed-aggression
  records (`publish_witnesses`), the anachronism encounter memory
  (`record_anachronism_encounter`) and every LOCAL memory about the player
  (`write_player_memory`: co-witness overhearing, object-interaction
  witnesses).
- `_reliability_metrics.py` — `record_fallback`, shared by all layers.

# Local Rules

- Treat prompt-variable wiring and agent response schemas as consumer contracts.
- Prefer consumer-side tests that prove downstream prompts or runtime code
  receive the new value.
- Coordinate schema changes with [cast schemas](/cast/schemas/AGENTS.md) and
  prompt changes with [prompts](/prompts/AGENTS.md).
- Narrative-affecting behavior may require approved eval evidence.
- `npc/dice.py` is in the mutation-testing scope (ADR-0005); keep it pure.

# Patterns

- New performer: subclass `BasePerformer`, pick the locale bundle in
  `__init__` (`get_narrator_prompts(language)` in `performers/narrator.py`), feed vars via
  `set_context(...)`, implement async `act()`. Vars persist between turns: drop
  optional ones with `clear_context(...)` first, as `performers/narrator.py` does.
- Structured output: `_send_json(prompt, response_model=SceneResponse)` as in
  `performers/scene_builder.py`; the strict path degrades on `NotImplementedError`.
- Player-visible NPC names go through `NPCCard.label_for_player`, as in
  `npc/ticker.py`'s `_departure_line` (ADR-0007 departure-names).
- Cold fallbacks call `record_fallback(agent, reason)` from
  `_reliability_metrics.py` (see `performers/narrator.py`).
- Locale-dependent phrases live in `make_locale_lookup` tables
  (`performers/narrator_labels.py`, `scene/player_gesture_phrases.py`), never inline strings.
- Keep a feature in one cohesive module; never split one flow across files to
  meet a size limit (ADR-0027).
- Graph memory writes and per-NPC state mutations are synchronous: apply them
  in a plain `for` loop, never via `async`/`asyncio.gather`.

# Anti-patterns

- Adding a `PromptSection` var without setting it in the consumer's
  `set_context`: the template skips it silently. Guarded by
  `tests/prompts/test_consumer_seam_contract.py`
  (`docs/decisions/0002-prompt-consumer-seam-contract-tests.md`).
- Composing English verb phrases for player actions; breaks Russian play
  (`docs/decisions/0010-language-neutral-player-action-contract.md`).
- Raising instead of degrading at cold fallback sites, or reworking them
  without data (`docs/decisions/0016-leave-cold-silent-fallbacks-unchanged.md`).
- Removing a resident from `Location.npcs_present` on an autonomous MOVE;
  residents left home for good (#373,
  `docs/decisions/0023-pin-scenes-to-persistent-places-and-anchor-npcs.md`).
- Streaming from a performer other than the Narrator, or streaming
  text a later stage may rewrite (`docs/decisions/0022-stream-narrator-prose-over-sse.md`).

# Related

- [Engine](/engine/AGENTS.md)
- [Knowledge](/knowledge/AGENTS.md)
- [Models](/models/AGENTS.md)
- [LLM](/llm/AGENTS.md)
- [Prompt tests](/tests/prompts/AGENTS.md)
