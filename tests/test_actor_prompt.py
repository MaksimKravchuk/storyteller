"""Tests for the Actor prompt template including physical_status."""

from __future__ import annotations

import allure
import pytest

from cast.actor_config import (
    _HOSTILE_GOAL_KINDS,
    _RECOVERY_GOAL_KINDS,
    _goal_coaching,
    goal_outcome_var,
    goal_prompt_vars,
)
from models.goal import Goal, GoalKind, GoalScope, GoalStatus, OffSceneOutcome, OffSceneOutcomeKind
from models.npc_card import NPCCard
from prompts.actor_prompts import (
    ACTOR_SYSTEM_ACTION,
    ACTOR_SYSTEM_DIALOGUE,
    GOAL_COACHING_AVOID,
    GOAL_COACHING_HOSTILE,
    GOAL_COACHING_RECOVERY,
    GOAL_COACHING_SOCIAL,
    get_actor_prompts,
)
from prompts.actor_prompts_ru import ACTOR_SYSTEM_DIALOGUE_RU
from tests._uuid_helpers import make_uuid
from tests.actor_helpers import BASE_ACTOR_PROMPT_VARS, render_actor_system


def _section_template(template, name: str) -> str:
    return next(section.template for section in template._sections if section.name == name)


def _section_required_vars(template, name: str) -> list[str]:
    return next(section.required_vars for section in template._sections if section.name == name)


@allure.epic("NPC Interaction")
@allure.feature("Actor prompt template")
class TestActorPromptPhysicalStatus:
    @allure.story("Physical status tag")
    @allure.title("Actor prompt template declares physical_status as a required variable")
    def test_physical_status_in_required_vars(self):
        assert "physical_status" in ACTOR_SYSTEM_DIALOGUE.required_vars

    @allure.story("Physical status tag")
    @allure.title("Actor prompt interpolates the NPC's physical status into the rendered system prompt")
    def test_prompt_contains_physical_status(self):
        rendered = render_actor_system(physical_status="wounded left arm")
        assert "wounded left arm" in rendered

    @allure.story("Physical status tag")
    @allure.title("Actor prompt tells the NPC to report status changes via the JSON envelope status field")
    def test_prompt_contains_status_field_instruction(self):
        rendered = render_actor_system()
        assert '"status"' in rendered

    @allure.story("Behavioral rules")
    @allure.title("Actor prompt instructs NPCs to go unconscious when their status reaches that threshold")
    def test_prompt_contains_behavioral_rule(self):
        rendered = render_actor_system()
        assert "unconscious" in rendered.lower()


@allure.epic("NPC Interaction")
@allure.feature("Actor prompt template")
class TestActorPromptMemorySection:
    @allure.story("Memory section")
    @allure.title("Actor memory section keeps the same required var in English and Russian")
    def test_memory_section_required_vars_remain_past_memories(self):
        assert _section_required_vars(ACTOR_SYSTEM_DIALOGUE, "memory") == ["past_memories"]
        assert _section_required_vars(ACTOR_SYSTEM_DIALOGUE_RU, "memory") == ["past_memories"]

    @allure.story("Memory section")
    @allure.title("Actor memory section describes memories as relevant recall, not only past interaction")
    def test_memory_section_wording_mentions_relevant_memories(self):
        english = _section_template(ACTOR_SYSTEM_DIALOGUE, "memory")
        russian = _section_template(ACTOR_SYSTEM_DIALOGUE_RU, "memory")

        assert "relevant memories you may draw on" in english
        assert "past interactions with this person" not in english
        assert "Релевантные воспоминания, на которые ты можешь опираться" in russian
        assert "прошлом общении с этим человеком" not in russian


@allure.epic("NPC Interaction")
@allure.feature("Actor prompt template")
class TestActorPromptRoleScopedReactions:
    """Regression guard for KER-21: the stimulus-response menu must not enumerate occupations.

    The pre-KER-21 prompt listed "A guard fights back, restrains, or calls for help. A
    merchant flees or screams. A warrior draws steel.", so every NPC — cook, carpenter,
    beggar — saw the full menu and gravitated toward the most dramatic entry. The fixed
    prompt refers to the NPC's own ``{npc_occupation}`` instead.
    """

    @allure.story("Role-scoped combat reactions")
    @allure.title("Actor constraints no longer enumerate guard / merchant / warrior reactions")
    def test_constraints_no_enumerated_role_menu(self):
        rendered = render_actor_system(npc_occupation="cook")
        lowered = rendered.lower()
        assert "guard fights back" not in lowered
        assert "merchant flees" not in lowered
        assert "warrior draws steel" not in lowered

    @allure.story("Role-scoped combat reactions")
    @allure.title("Actor constraints reference the NPC's own occupation so reactions stay in character")
    def test_constraints_reference_own_occupation(self):
        rendered = render_actor_system(npc_occupation="cook")
        # The constraints section should bind the combat reaction to THIS NPC's occupation.
        assert "cook" in rendered

    @allure.story("Role-scoped combat reactions")
    @allure.title("Actor constraints still instruct NPCs to act physically when attacked")
    def test_constraints_preserve_physical_action_rule(self):
        rendered = render_actor_system()
        lowered = rendered.lower()
        assert "attack" in lowered
        assert "actions, not just words" in lowered

    @allure.story("Role-scoped combat reactions")
    @allure.title("Actor constraints still emit DICE ROLL instruction and describe the mood/status JSON fields")
    def test_constraints_preserve_dice_mood_status_rules(self):
        rendered = render_actor_system()
        assert "[DICE ROLL]" in rendered
        assert '"mood"' in rendered
        assert '"status"' in rendered


@allure.epic("NPC Interaction")
@allure.feature("Actor prompt template")
class TestActorPromptSituationalRegister:
    """Regression guard for KER-22: the Actor must not clamp every reply to 1-3
    sentences, and must treat ``speech_style`` examples as style cues rather
    than literal catchphrases to echo every turn.
    """

    @allure.story("Situational register")
    @allure.title("Actor constraints no longer impose a hard 1-3 sentence length clamp")
    def test_no_hard_length_clamp(self):
        rendered = render_actor_system()
        lowered = rendered.lower()
        # The old clamp was "Keep responses concise — 1-3 sentences typically."
        assert "1-3 sentences" not in lowered
        assert "1–3 sentences" not in lowered

    @allure.story("Situational register")
    @allure.title("Actor constraints tie response length to the situation, not a fixed quota")
    def test_constraints_situational_length_guidance(self):
        rendered = render_actor_system()
        lowered = rendered.lower()
        assert "match response length to the situation" in lowered
        # The guidance distinguishes challenge/shout from conversational exchanges.
        assert "challenge" in lowered
        assert "introduction" in lowered

    @allure.story("Speech style as cues")
    @allure.title("Actor constraints forbid echoing quoted example phrases from speech_style")
    def test_constraints_reject_verbatim_style_echo(self):
        rendered = render_actor_system()
        lowered = rendered.lower()
        assert "style cues" in lowered
        assert "verbatim" in lowered
        assert "paraphrase" in lowered
        assert "catchphrase" in lowered


@allure.epic("NPC Interaction")
@allure.feature("Actor prompt template")
class TestActorPromptOutputModes:
    """The Actor system prompt uses two distinct templates for two output modes.

    Dialogue mode keeps the narration/mood/status/revealed_names envelope.
    Action mode (NPC autonomous turn) emits the action/type/target schema
    instead — the two templates are mutually exclusive so the LLM is never
    asked to satisfy both envelopes at once.
    """

    @allure.story("Output mode gating")
    @allure.title("Dialogue mode renders the narration envelope schema and not the action schema")
    def test_dialogue_mode_contains_envelope_schema(self):
        rendered = render_actor_system()
        assert '"narration"' in rendered
        assert '"revealed_names"' in rendered
        assert "ATTACK|TALK|MOVE" not in rendered

    @allure.story("Output mode gating")
    @allure.title("Action mode renders the action/type/target schema and not the narration envelope")
    def test_action_mode_contains_action_schema(self):
        rendered = render_actor_system(mode="action")
        assert "ATTACK|TALK|MOVE|IDLE|STEALTH|PERSUADE|DECEIVE|INTIMIDATE" in rendered
        assert '"action"' in rendered
        assert '"target"' in rendered
        assert '"narration"' not in rendered
        assert '"revealed_names"' not in rendered

    @allure.story("Output mode gating")
    @allure.title("Action mode keeps the shared constraints block (dice, in-character, physical status)")
    def test_action_mode_preserves_common_constraints(self):
        rendered = render_actor_system(mode="action")
        assert "[DICE ROLL]" in rendered
        assert "Stay in character" in rendered
        assert "Your physical status:" in rendered

    @allure.story("Output mode gating")
    @allure.title("Russian catalog mirrors the output-mode split")
    def test_russian_catalog_action_mode(self):
        rendered = ACTOR_SYSTEM_DIALOGUE_RU.render(
            npc_name="Guard",
            npc_occupation="city guard",
            location_name="forum",
            npc_biography="A loyal soldier.",
            personality_traits="brave, stern",
            speech_style="curt",
            npc_appearance="tall, armored",
            npc_inventory="spear, shield",
            accessible_knowledge="The forum closes at dusk.",
            current_mood="neutral",
            physical_status="healthy",
            language="English",
        )
        assert '"narration"' in rendered
        assert "ATTACK|TALK|MOVE|IDLE|STEALTH|PERSUADE|DECEIVE|INTIMIDATE" not in rendered

    @allure.story("Output mode gating")
    @allure.title("Dialogue and action templates are mutually exclusive — each has exactly one output section")
    def test_dialogue_and_action_templates_are_mutually_exclusive(self):
        dialogue_section_names = {section.name for section in ACTOR_SYSTEM_DIALOGUE._sections}
        action_section_names = {section.name for section in ACTOR_SYSTEM_ACTION._sections}
        assert "output_dialogue" in dialogue_section_names
        assert "output_action" not in dialogue_section_names
        assert "output_action" in action_section_names
        assert "output_dialogue" not in action_section_names

    @allure.story("Goal section parity")
    @allure.title("English and Russian Actor templates declare the same goal vars")
    def test_goal_section_parity(self):
        goal_vars = {
            "goal_kind",
            "goal_target",
            "goal_turns_pursued",
            "goal_description",
            "goal_last_action",
            "goal_progress_notes",
            "goal_last_outcome",
        }
        assert goal_vars.issubset(set(ACTOR_SYSTEM_DIALOGUE.required_vars))
        assert goal_vars.issubset(set(ACTOR_SYSTEM_DIALOGUE_RU.required_vars))


@allure.epic("NPC Interaction")
@allure.feature("Actor prompt template")
class TestActorPromptOffSceneOutcome:
    """Consumer seam: an off-scene ``last_outcome`` must reach the Actor prompt body.

    The producer is the background ticker (``cast.npc_background_tick``)
    which stamps ``Goal.last_outcome``; the consumer is the rendered Actor
    system prompt. These tests assert the var actually lands in the prompt
    text for non-KILL goals, and is *absent* for KILL so the combat prompt
    stays byte-for-byte unchanged.
    """

    @allure.story("Off-scene outcome")
    @allure.title("A non-KILL goal's last_outcome is interpolated into the rendered Actor prompt")
    def test_non_kill_outcome_reaches_prompt(self):
        npc = NPCCard(
            name="Cassia",
            occupation="thief",
            life_goal=Goal(kind=GoalKind.ACQUIRE, description="the senator's ledger"),
        )
        assert npc.life_goal is not None
        npc.life_goal.last_outcome = OffSceneOutcome(
            kind=OffSceneOutcomeKind.ACQUIRE_SECURED, detail="the senator's ledger"
        )

        rendered = self._render_with_goal(npc, "English")

        assert "While you were away" in rendered
        assert "secured the senator's ledger" in rendered

    @allure.story("Off-scene outcome")
    @allure.title("Russian sessions render the outcome in Russian, not mixed-language English")
    def test_outcome_localized_in_russian(self):
        npc = NPCCard(
            name="Cassia",
            occupation="thief",
            life_goal=Goal(kind=GoalKind.ACQUIRE, description="реликвия"),
        )
        assert npc.life_goal is not None
        npc.life_goal.last_outcome = OffSceneOutcome(kind=OffSceneOutcomeKind.ACQUIRE_SECURED, detail="реликвия")

        rendered = self._render_with_goal(npc, "Russian", template=ACTOR_SYSTEM_DIALOGUE_RU)

        assert "добыл(а) желаемое: реликвия" in rendered
        assert "secured" not in rendered

    @allure.story("Off-scene outcome")
    @allure.title("A KILL goal renders no off-scene outcome section (combat prompt unchanged)")
    def test_kill_goal_omits_outcome_section(self):
        npc = NPCCard(
            name="Brutus",
            occupation="former legionary",
            life_goal=Goal(kind=GoalKind.KILL, description="Avenge brother by killing Marcus"),
        )

        rendered = self._render_with_goal(npc, "English")

        assert "While you were away" not in rendered

    def _render_with_goal(self, npc: NPCCard, language: str, template=ACTOR_SYSTEM_DIALOGUE) -> str:
        goal_vars = goal_prompt_vars(npc, "Marcus", language) or {}
        outcome_text = goal_outcome_var(npc, language)
        extra = {} if outcome_text is None else {"goal_last_outcome": outcome_text}
        return template.render(**{**BASE_ACTOR_PROMPT_VARS, **goal_vars, **extra})


_HOSTILE_DISTINCTIVE = "commit to ATTACK now"


_SOCIAL_DISTINCTIVE = "through conversation"


_AVOID_DISTINCTIVE = "steer clear"


_RECOVERY_DISTINCTIVE = "recover and conserve"


_SOCIAL_KINDS: tuple[GoalKind, ...] = (
    GoalKind.BEFRIEND,
    GoalKind.COURT,
    GoalKind.GOSSIP,
    GoalKind.TRADE,
    GoalKind.HELP,
    GoalKind.WARN,
    GoalKind.ASK,
    GoalKind.ACQUIRE,
    GoalKind.PROTECT,
    GoalKind.ERRAND,
)


@allure.epic("NPC Interaction")
@allure.feature("Actor goal coaching")
class TestGoalCoachingSelection:
    """``_goal_coaching`` maps every kind to exactly one non-empty locale bank."""

    @allure.story("Category mapping")
    @allure.title("Hostile kinds get the combat escalation bank")
    @pytest.mark.parametrize(
        "kind",
        [GoalKind.KILL, GoalKind.PURSUE, GoalKind.DEFEND, GoalKind.FLEE, GoalKind.FLEE_SCENE],
    )
    def test_hostile_kinds_get_hostile_bank(self, kind: GoalKind) -> None:
        assert kind in _HOSTILE_GOAL_KINDS
        assert _goal_coaching(kind, "English") == GOAL_COACHING_HOSTILE

    @allure.story("Category mapping")
    @allure.title("Social and neutral kinds get the social bank")
    @pytest.mark.parametrize("kind", _SOCIAL_KINDS)
    def test_social_kinds_get_social_bank(self, kind: GoalKind) -> None:
        assert _goal_coaching(kind, "English") == GOAL_COACHING_SOCIAL

    @allure.story("Category mapping")
    @allure.title("Recovery kinds (REST/EAT) get the conserve-yourself bank")
    @pytest.mark.parametrize("kind", [GoalKind.REST, GoalKind.EAT])
    def test_recovery_kinds_get_recovery_bank(self, kind: GoalKind) -> None:
        assert kind in _RECOVERY_GOAL_KINDS
        assert _goal_coaching(kind, "English") == GOAL_COACHING_RECOVERY

    @allure.story("Category mapping")
    @allure.title("AVOID gets its own disengage bank")
    def test_avoid_gets_avoid_bank(self) -> None:
        assert _goal_coaching(GoalKind.AVOID, "English") == GOAL_COACHING_AVOID

    @allure.story("Exhaustiveness")
    @allure.title("Every GoalKind maps to exactly one non-empty coaching bank")
    def test_every_kind_maps_to_one_bank(self) -> None:
        banks = {GOAL_COACHING_HOSTILE, GOAL_COACHING_SOCIAL, GOAL_COACHING_AVOID, GOAL_COACHING_RECOVERY}
        assert len(banks) == 4  # the four banks are distinct
        for kind in GoalKind:
            coaching = _goal_coaching(kind, "English")
            assert coaching
            assert coaching in banks

    @allure.story("Combat preservation")
    @allure.title("Hostile bank keeps the verbatim STEALTH→ATTACK escalation")
    def test_hostile_bank_is_verbatim_escalation(self) -> None:
        assert _HOSTILE_DISTINCTIVE in GOAL_COACHING_HOSTILE
        assert "STEALTH" in GOAL_COACHING_HOSTILE


@allure.epic("NPC Interaction")
@allure.feature("Actor goal coaching")
class TestGoalCoachingLocaleAware:
    """Coaching is locale-aware — an RU Actor must not receive English coaching."""

    @allure.story("Locale")
    @allure.title("Russian coaching banks are Cyrillic, not the English fallback")
    @pytest.mark.parametrize("kind", [GoalKind.KILL, GoalKind.BEFRIEND, GoalKind.AVOID, GoalKind.REST])
    def test_russian_coaching_is_cyrillic(self, kind: GoalKind) -> None:
        english = _goal_coaching(kind, "English")
        russian = _goal_coaching(kind, "Russian")

        assert russian != english
        assert any("а" <= ch.lower() <= "я" for ch in russian)


def _npc_with_goal(kind: GoalKind) -> NPCCard:
    npc = NPCCard(name="Drusilla", occupation="herbalist")
    npc.uuid = make_uuid("npc-drusilla")
    npc.life_goal = Goal(scope=GoalScope.LIFE, kind=kind, description="standing agenda")
    return npc


@allure.epic("NPC Interaction")
@allure.feature("Actor goal coaching")
class TestGoalCoachingReachesPromptBody:
    """Consumer seam: the selected coaching renders into the goal section body."""

    @allure.story("Consumer seam")
    @allure.title("A social-kind goal renders social coaching, not combat coaching (EN + RU)")
    @pytest.mark.parametrize("language", ["English", "Russian"])
    def test_social_goal_renders_social_coaching(self, language: str) -> None:
        npc = _npc_with_goal(GoalKind.BEFRIEND)
        goal_vars = goal_prompt_vars(npc, "Livia", language)
        assert goal_vars is not None

        rendered = get_actor_prompts(language).system_action.render(**goal_vars)

        if language == "English":
            assert _SOCIAL_DISTINCTIVE in rendered
            assert _HOSTILE_DISTINCTIVE not in rendered

    @allure.story("Consumer seam")
    @allure.title("A combat-kind goal still renders the unchanged combat coaching")
    def test_combat_goal_renders_combat_coaching(self) -> None:
        npc = _npc_with_goal(GoalKind.KILL)
        goal_vars = goal_prompt_vars(npc, "Marcus", "English")
        assert goal_vars is not None

        rendered = get_actor_prompts("English").system_action.render(**goal_vars)

        assert _HOSTILE_DISTINCTIVE in rendered
        assert _SOCIAL_DISTINCTIVE not in rendered


def _kill_marcus(npc_name: str = "Brutus") -> NPCCard:
    return NPCCard(
        name=npc_name,
        occupation="former legionary",
        life_goal=Goal(
            kind=GoalKind.KILL,
            description="Avenge brother by killing Marcus",
            target_uuid=make_uuid("npc-marcus"),
        ),
    )


@allure.epic("NPC Interaction")
@allure.feature("NPC autonomous goals")
class TestGoalPromptVars:
    """``goal_prompt_vars`` gates the optional Actor goal section by NPC state."""

    @allure.story("Section gating")
    @allure.title("Returns None when the NPC has no goal at all")
    def test_no_goal_returns_none(self) -> None:
        npc = NPCCard(name="Anon", occupation="merchant")
        assert goal_prompt_vars(npc, "Marcus", "English") is None

    @allure.story("Section gating")
    @allure.title("Returns None when the goal exists but is no longer ACTIVE")
    def test_completed_goal_returns_none(self) -> None:
        npc = _kill_marcus()
        assert npc.life_goal is not None
        npc.life_goal.status = GoalStatus.COMPLETED
        assert goal_prompt_vars(npc, "Marcus", "English") is None

    @allure.story("Active goal rendering")
    @allure.title("Active goal returns the full var bundle the prompt section expects")
    def test_active_goal_returns_full_vars(self) -> None:
        npc = _kill_marcus()
        assert npc.life_goal is not None
        npc.life_goal.last_attempted_action = "STEALTH"
        npc.life_goal.record_progress("approached the table from the shadows")

        rendered = goal_prompt_vars(npc, "Marcus", "English")

        assert rendered is not None
        assert rendered["goal_kind"] == "kill"
        assert rendered["goal_target"] == "Marcus"
        assert rendered["goal_description"] == "Avenge brother by killing Marcus"
        assert rendered["goal_last_action"] == "STEALTH"
        assert "approached the table" in rendered["goal_progress_notes"]
        # A KILL goal is hostile — the coaching var carries the combat escalation.
        assert "commit to ATTACK now" in rendered["goal_coaching"]

    @allure.story("Active goal rendering")
    @allure.title("Empty progress and unset last_action render fallbacks instead of the empty string")
    def test_fallbacks_when_no_history(self) -> None:
        npc = _kill_marcus()
        rendered = goal_prompt_vars(npc, None, "English")

        assert rendered is not None
        assert rendered["goal_target"] == "(unspecified)"
        assert rendered["goal_last_action"] == "(none yet)"
        assert "no notes yet" in rendered["goal_progress_notes"]

    @allure.story("Off-scene outcome")
    @allure.title("goal_outcome_var is None when the life goal has no recorded outcome")
    def test_no_outcome_var_when_unset(self) -> None:
        npc = _kill_marcus()
        assert goal_outcome_var(npc, "English") is None

    @allure.story("Off-scene outcome")
    @allure.title("goal_outcome_var renders the structured outcome as a localized sentence")
    def test_outcome_var_localized(self) -> None:
        npc = NPCCard(
            name="Cassia",
            occupation="thief",
            life_goal=Goal(kind=GoalKind.ACQUIRE, description="the senator's ledger"),
        )
        assert npc.life_goal is not None
        npc.life_goal.last_outcome = OffSceneOutcome(
            kind=OffSceneOutcomeKind.ACQUIRE_SECURED, detail="the senator's ledger"
        )

        assert goal_outcome_var(npc, "English") == "secured the senator's ledger"
        assert goal_outcome_var(npc, "Russian") == "добыл(а) желаемое: the senator's ledger"

    @allure.story("Off-scene outcome")
    @allure.title("goal_outcome_var surfaces a completed life goal's outcome (consumer-seam gap)")
    def test_outcome_var_survives_goal_completion(self) -> None:
        npc = NPCCard(
            name="Cassia",
            occupation="thief",
            life_goal=Goal(kind=GoalKind.ACQUIRE, description="a relic"),
        )
        assert npc.life_goal is not None
        npc.life_goal.status = GoalStatus.COMPLETED
        npc.life_goal.last_outcome = OffSceneOutcome(kind=OffSceneOutcomeKind.ACQUIRE_SECURED, detail="a relic")

        # select_active_goal would drop a COMPLETED goal, but the outcome must still surface.
        assert goal_prompt_vars(npc, None, "English") is None
        assert goal_outcome_var(npc, "English") == "secured a relic"
