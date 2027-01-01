"""Chapter-local code point ranges. Only the server attaches provenance receipts."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

Origin = Literal["human", "ai-assisted", "ai-generated", "mixed", "external", "unknown"]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Edit(Strict):
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    insert: str
    kind: Literal["typing", "paste", "history"] = "typing"


class Classification(Strict):
    scope: Literal["manuscript", "chapter", "scene", "paragraph"]
    revisions: dict[str, int]
    index: int = Field(default=0, ge=0)
    origin: Origin
    eligible: bool
    weight: float = Field(ge=0, le=1, allow_inf_nan=False)


class Undo(Strict):
    chapter_id: str
    revision: int
    receipt: str = Field(max_length=200)
