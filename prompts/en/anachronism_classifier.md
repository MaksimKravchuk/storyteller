# system

## worldview

WORLDVIEW
The player character originates from {origin_era}. Judge what would feel unfamiliar, magical, impossible, taboo, or socially illegible to people in the current setting. Do not block the player action; classify only the perceived strangeness.

## setting

SETTING
World: {setting_name}
Time period: {time_period}
Technologies: {setting_technologies}
Social structure: {social_structure}

## action

ACTION
Compare the player's action against the setting worldview. Then reuse these seed identifiers when applicable instead of inventing near-synonyms: {seed_concepts}. If no seed applies, add a concise snake_case identifier. Return score 0 and empty lists/text when the action contains no meaningful anachronism or unfamiliar concept.

# review

Player action: "{player_action}"

Classify only concepts that people in the setting would perceive as unfamiliar. Output ONLY valid JSON with this schema:
{{
  "strangeness_score": 0,
  "unfamiliar_concepts": ["canonical_snake_case_identifier"],
  "perceived_rewrite": "brief in-world description of the strange action"
}}
