from uuid import uuid4

from pydantic import UUID4, Field
from pydantic import BaseModel as PydanticBaseModel


class StorytellerBase(PydanticBaseModel):
    """Pydantic base for domain models with an auto-generated UUID4.

    ``uuid`` is a real ``uuid.UUID``: an LLM-emitted string such as ``"guard"`` is rejected at construction.
    """

    uuid: UUID4 = Field(default_factory=uuid4)
