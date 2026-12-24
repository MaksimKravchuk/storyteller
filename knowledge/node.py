"""Knowledge node — a single fact, memory, or rumour in the knowledge graph."""

from __future__ import annotations

from enum import Enum, IntEnum
from uuid import UUID

from pydantic import Field

from knowledge import salience as salience_presets
from models.base_model import StorytellerBase


class KnowledgeScope(IntEnum):
    """How widely a piece of knowledge is known."""

    LOCAL = 1
    CITY = 2
    REGION = 3
    COUNTRY = 4
    WORLD = 5


class KnowledgeSource(Enum):
    """How the knowledge was obtained."""

    FACT = "fact"  # Objectively true
    RUMOR = "rumor"  # May be inaccurate
    PERSONAL_EXPERIENCE = "personal"  # Known from direct experience
    HEARSAY = "hearsay"  # Heard from someone else


class CanonSource(Enum):
    """Whether a node reflects researched history or in-session player actions."""

    HISTORICAL = "historical"  # Wikipedia / DataMiner-sourced "what history says"
    SESSION = "session"  # Player-caused "what happened in this session"


class EdgeType(Enum):
    """Types of relationships between knowledge nodes."""

    WITNESSED = "witnessed"
    TOLD_BY = "told_by"


class KnowledgeNode(StorytellerBase):
    """A single fact / memory in the knowledge graph.

    ``subject``/``object``/``action``/``outcome`` are optional structured slots, filled only where the
    data is cheap to extract (combat, dialogue, event effects). ``subject_id`` is the canonical UUID of
    the entity the memory is about, unlike the free-text ``subject`` name.
    """

    text: str
    scope: KnowledgeScope = KnowledgeScope.LOCAL
    source: KnowledgeSource = KnowledgeSource.FACT
    canon: CanonSource = CanonSource.HISTORICAL
    required_education: int = 0  # 0-10
    tags: list[str] = []
    location_id: UUID | None = None
    timestamp: float | None = None  # Game-clock time when learned
    salience: float = Field(default=salience_presets.DEFAULT, ge=0.0, le=1.0)
    valence: float = Field(default=0.0, ge=-1.0, le=1.0)  # Signed felt charge: -1 bad … +1 good
    charge_intensity: float = Field(default=0.0, ge=0.0, le=1.0)  # Pre-decay strength of feeling
    charge_category: str = ""  # Key into knowledge.charge.AXIS_SIGNATURES
    subject: str | None = None
    object: str | None = None
    action: str | None = None
    outcome: str | None = None
    subject_id: UUID | None = None
