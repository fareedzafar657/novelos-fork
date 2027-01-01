"""Owner-only language and role profiles. History contains measurements, never sample prose."""

from typing import Literal

from pydantic import Field, model_validator
from sqlmodel import SQLModel, UniqueConstraint

from .base import fk, id_field, json_field
from .localization import Language
from .world_events import Key, Label, Strict


class VoiceLayer(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("project_id", "identity"),)
    id: str = id_field()
    project_id: str = fk("project")
    identity: str
    revision: int
    config: dict = json_field()
    versions: list = json_field([])


class Passage(Strict):
    chapter: Key
    revision: int = Field(ge=0)
    unit: Literal["chapter", "scene", "paragraph"] = "chapter"
    index: int = Field(default=0, ge=0)


class Example(Strict):
    sample: Key | None = None
    passage: Passage | None = None
    weight: float = Field(default=1, gt=0, le=1, allow_inf_nan=False)

    @model_validator(mode="after")
    def one(self):
        if bool(self.sample) == bool(self.passage):
            raise ValueError("Choose one sample or one saved passage.")
        return self


class Settings(Strict):
    scope: Literal["author", "project", "narrator", "character", "scene"]
    language: Language
    name: Label
    listener: str = Field(default="", max_length=120)
    context: str = Field(default="", max_length=240)
    instruction: str = Field(default="", max_length=600)
    mode: Literal["off", "review", "guide"] = "review"
    automatic: bool = False
    examples: list[Example] = Field(default_factory=list, max_length=100)
    muted: list[Literal["rhythm", "dialogue", "diction", "viewpoint"]] = Field(default_factory=list, max_length=4)

    @model_validator(mode="after")
    def limits(self):
        if self.automatic and (self.scope not in ("author", "project", "narrator") or self.examples):
            raise ValueError("Automatic mode uses eligible manuscript chapters instead of manual selections.")
        if self.listener and self.scope != "character":
            raise ValueError("Listeners apply to character voices.")
        if self.scope == "scene" and self.mode == "guide":
            raise ValueError("Scene profiles are local review tools.")
        if self.mode == "guide" and not self.instruction:
            raise ValueError("Write the instruction agents may use.")
        self.language = self.language.lower()
        return self


class Save(Strict):
    id: Key | None = None
    revision: int = Field(ge=0)
    settings: Settings


class Revision(Strict):
    revision: int = Field(ge=1)


class Review(Revision):
    passage: Passage


class ExceptionNote(Review):
    reason: str = Field(max_length=280)


class Compare(Revision):
    other: Key
    project: Key
    version: int = Field(ge=1)
