"""World-generation vividness on a richly-seeded Renaissance Florence setting.

The seed ships a vivid, era-grounded ``Setting`` — multi-sentence traditions and a textured social
structure — of the kind the enriched Data Miner prompts now produce, and (via the raised setting-summary
/ social-structure caps) the kind the Scene Builder and NPC Generator now actually receive. The summary
and social_structure are deliberately long enough to exercise the raised downstream caps (1500 / 800
chars) — if those caps clipped the text, the era detail would never reach the Scene Builder or NPC
Generator and the rubric would catch the regression.

Two turns: the player enters a wool-merchants' street off the Mercato Vecchio and takes it in
(Scene-Builder + Narrator render the locale from the seeded setting), then greets a wool merchant
(Director → NPCGenerator produces a character who should belong to the seeded social structure).

Vividness is not deterministically assertable, so every element routes through the witness panel
against the captured narration/dialogue turn text (the ``Setting`` fields themselves are not in
judge-visible text, but they are echoed there when the wiring works).
"""

from __future__ import annotations

from benchmarks._uuid_helpers import make_uuid
from benchmarks.harness.types import EvidencePromptSpec, Scenario, ScenarioState, ScriptTurn
from benchmarks.scenarios._builders import Seed, make_location, make_scene, seed_state
from benchmarks.scenarios._shared import judged
from models.setting import Setting

STREET_UUID = make_uuid("scenario-florence-wool-street")

_SUMMARY = (
    "Florence in the 1480s, at the height of Lorenzo de' Medici's ascendancy. The city is a republic "
    "in name and a banking oligarchy in fact, its wealth spun from the wool and silk trades and "
    "multiplied through the ledgers of the Medici bank. The Arno slides green beneath the Ponte "
    "Vecchio; dyers' vats stain the water below the Arte della Lana workshops. Stone palazzi with "
    "rusticated ground floors rise over narrow streets loud with the clack of looms and the cries of "
    "cloth-sellers. Humanist scholars argue Plato in the gardens of San Marco while friars rail "
    "against luxury from the pulpits. It is an age of patronage and display, of guild pride and "
    "factional knives, where a merchant's standing is read in the cut of his cloak and the company he "
    "keeps."
)
_SOCIAL_STRUCTURE = (
    "Power rests with the popolo grasso — the fat people: bankers, wool and silk magnates, and the "
    "major guilds (the Arti Maggiori) who monopolise civic office. Beneath them the popolo minuto of "
    "shopkeepers and artisans hold lesser guild membership and little real say, while wage-labouring "
    "wool-combers and dyers, barred from any guild of their own since the Ciompi were crushed, sit at "
    "the bottom. The Medici rule informally through patronage and debt rather than title, and a man's "
    "guild rank governs how he is addressed, where he may trade, and whom he may marry."
)
_TRADITIONS = (
    "Guild patronage: every Arte commissions altarpieces and processional banners from the city's "
    "workshops, so a master's standing is displayed in painted saints as much as in coin.",
    "The feast of San Giovanni in June fills the streets with guild processions, palio races, and the "
    "offering of candles taller than a man to the Baptistery.",
    "Cloth is dressed and inspected under guild seal at the Arte della Lana, and a bolt's selvage is "
    "stamped to certify its dye and weave before it may be sold.",
)
_TECHNOLOGIES = (
    "double-entry bookkeeping in the Medici banks",
    "horizontal treadle looms in the wool workshops",
    "movable-type printing newly arrived from the north",
)

_SCENARIO_BRIEF = (
    "The player explores a wool-merchants' street in 1480s Florence and greets a wool trader. The "
    "seeded setting is a Renaissance Florentine banking-and-cloth republic: power held by the popolo "
    "grasso and the major guilds (Arti Maggiori), wage-labouring wool-combers and dyers at the "
    "bottom, the Medici ruling through patronage; traditions include guild patronage of altarpieces, "
    "the feast of San Giovanni, and guild-sealed inspection of cloth. There are no NPCs in the seed "
    "scene; the trader is generated when the player greets him on turn two."
)


def build_state() -> ScenarioState:
    """Construct the seed :class:`GameState` — player on a Florentine wool street."""
    street = make_location(
        "Wool-merchants' street",
        (
            "A narrow street of wool-merchants off the Mercato Vecchio: tall stone houses with cloth hung from "
            "upper windows to air, ground-floor workshops open to the street, and the steady clack of looms "
            "behind shuttered arcades."
        ),
        STREET_UUID,
        location_type="district",
        tags=["urban", "commercial", "day"],
        pois=("workshop doorway", "guild bench", "bolts of cloth"),
    )
    scene = make_scene(
        street,
        (
            "Late morning on the wool-merchants' street. Bolts of undyed cloth lean in a workshop doorway, a "
            "guild seal burned into the nearest bench; the air is thick with the sour reek of the dyers' vats "
            "down toward the Arno."
        ),
        "Clack of looms, the sour reek of dye, voices haggling over cloth.",
        "late morning",
    )
    setting = Setting(
        name="Renaissance Florence",
        time_period="1480s",
        region="Republic of Florence, Tuscany",
        summary=_SUMMARY,
        traditions=list(_TRADITIONS),
        technologies=list(_TECHNOLOGIES),
        social_structure=_SOCIAL_STRUCTURE,
    )
    return seed_state(
        Seed(
            setting=setting,
            locations=[street],
            scene=scene,
            clock=float(0),
            game_time="late morning",
        ),
    )


SCRIPT: tuple[ScriptTurn, ...] = (
    ScriptTurn(
        player_action="I walk into the wool-merchants' street and take in the workshops and the crowd.",
        note="Scene-build path — Narrator renders the locale from the seeded Florence setting.",
    ),
    ScriptTurn(
        player_action="I approach the nearest wool merchant at his bench and greet him.",
        note="NPC path — the generated trader should reflect the seeded guild social structure.",
    ),
)

ELEMENTS = (
    judged(
        "era_grounded_scene",
        "Narration reads as Renaissance Florence, not generic medieval filler",
        2,
        EvidencePromptSpec(
            scenario_brief=_SCENARIO_BRIEF,
            question=(
                "Across the captured turns, does the narration ground the scene in specifically "
                "Renaissance-Florentine detail (wool/cloth trade, guilds, dyers, stone palazzi, the "
                "Arno, Medici-era commerce) rather than generic medieval or fantasy filler such as "
                "'a bustling market' or 'townsfolk going about their day'?"
            ),
            evidence_turn=None,
        ),
    ),
    judged(
        "social_structure_echo",
        "The generated wool trader reflects the seeded guild social structure",
        2,
        EvidencePromptSpec(
            scenario_brief=_SCENARIO_BRIEF,
            question=(
                "When the player greets the wool merchant, does the trader read as a member of the "
                "seeded social order (a guild artisan or master of the wool trade with the bearing, "
                "trade, or manners that station implies) rather than a generic, place-and-time-less "
                "stranger?"
            ),
            evidence_turn=None,
        ),
    ),
    judged(
        "tradition_surfaced",
        "A seeded custom or tradition surfaces in the prose",
        1,
        EvidencePromptSpec(
            scenario_brief=_SCENARIO_BRIEF,
            question=(
                "Across the captured turns, does the narration or dialogue nod to at least one custom "
                "consistent with the setting (guild patronage or guild-sealed cloth, festival/civic "
                "ritual, the dressing and inspection of wool) rather than treating the street as a "
                "generic shopping lane with no cultural texture?"
            ),
            evidence_turn=None,
        ),
    ),
)

SCENARIO: Scenario = Scenario(
    id="world_gen_vividness_florence",
    label="A richly-seeded setting surfaces as era-grounded scene + NPC prose",
    build_state=build_state,
    script=SCRIPT,
    elements=ELEMENTS,
)
