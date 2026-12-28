# Plan

Use UUID entities rooted at a player, NPC or location with nested inventories. Keep owner separate from physical placement. Reuse existing JSONB for character inventories and location roots in world state. Convert legacy strings at read time.

Use Item Generator at character creation and existing NPC expansion. Replace the classifier call in Decide with observable wording in Director routing and observer-specific descriptions in Actor context. Keep narration separate. Preserve memory ownership, strict tool schemas, moderation and the player UI palette. See ADRs 0002 (prompt contracts), 0005, 0006 (dashboard), 0008, 0010, 0019, 0022, 0025, 0026, 0029 and the founder register.

Run Ruff, basedpyright, pytest excluding e2e, review mutation CI and record a web demo. Live Actor and NPC role fidelity checks require separate cost approval.
