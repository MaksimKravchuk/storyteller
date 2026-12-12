"""Prompt templates for the NPC Generator agent.

The text lives in ``prompts/en/npc_generator.md`` and ``prompts/ru/npc_generator.md``;
this module loads it and exposes the locale-aware lookup.
"""

from __future__ import annotations

from dataclasses import dataclass

from prompts.base_template import PromptTemplate
from prompts.loader import load_prompts
from prompts.locales import Locale, make_locale_lookup

_EN = load_prompts("npc_generator", "en")
_RU = load_prompts("npc_generator", "ru")

NPC_GENERATOR_SYSTEM = _EN.template("system")
NPC_GENERATOR_CREATE = _EN.template("create")
NPC_GENERATOR_SYSTEM_RU = _RU.template("system")
NPC_GENERATOR_CREATE_RU = _RU.template("create")


@dataclass(frozen=True)
class NPCGeneratorPrompts:
    """Per-locale NPC-generator prompt bundle.

    ``system`` renders as the NPC Generator's system prompt (role,
    setting, output-language instruction). ``create`` is the per-request
    user message template that names the NPC role and spells out the
    JSON schema the LLM must return.
    """

    system: PromptTemplate
    create: PromptTemplate


get_npc_generator_prompts = make_locale_lookup(
    {
        Locale.ENGLISH: NPCGeneratorPrompts(system=NPC_GENERATOR_SYSTEM, create=NPC_GENERATOR_CREATE),
        Locale.RUSSIAN: NPCGeneratorPrompts(system=NPC_GENERATOR_SYSTEM_RU, create=NPC_GENERATOR_CREATE_RU),
    }
)
