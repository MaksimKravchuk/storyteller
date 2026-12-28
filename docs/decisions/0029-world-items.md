---
type: Decision
title: "Persist world items and limit observations to visible evidence"
status: draft
governs:
  - models/inventory.py
  - models/world_state.py
  - cast/director/decide.py
  - cast/director/world_effects.py
  - cast/performers/actor.py
---

# ADR-0029 — World items and NPC perception

Status: Proposed

## Context

Text inventory loses identity on transfer. The per-action classifier from ADR-0026 rewrites one line for all addressed NPCs and misses silent, persistent clues. Bystanders can still receive raw actions.

## Decision and rationale

Store an item once, under its current holder, place or container. A UUID survives moves. Nested storage in existing JSONB lets a bag move with its contents without synchronizing a second index. Ownership is independent. Legacy strings load as ordinary items. Older builds cannot read the new saves.

Replace the third Decide call in ADR-0026. Moderation and routing remain concurrent. The Director describes observable actions during existing routing. Generate era-specific evidence at creation and filter it by visibility and inspection. The Actor interprets evidence through local knowledge. Store personal observations in the knowledge graph. Avoid feeding hidden inventory, true names or a universal strangeness score to observers.

## Verification and guardrails

Exercise persistence, container cycles, hidden contents, transfers, different inspection levels, speech and recalling observations. Verify both Actor modes and both languages. Model requests never assign item IDs or move an item from a remote location.
