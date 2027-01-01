"""Local provenance of a complete, independently editable branch book."""

from pydantic import Field as InputField
from pydantic import model_validator
from sqlmodel import Field, SQLModel

from .base import json_field
from .world_events import Key, Label, Strict


class StoryBranch(SQLModel, table=True):
    project_id: str = Field(primary_key=True, foreign_key="project.id", ondelete="CASCADE")
    # Parent deletion must not remove the branch or its comparison base.
    parent_id: str = Field(index=True)
    confirmation: str = Field(unique=True)
    base: dict = json_field()


class Point(Strict):
    event: Key | None = None
    chapter: Key | None = None
    scene: Key | None = None

    @model_validator(mode="after")
    def valid(self):
        if bool(self.event) == bool(self.chapter) or (self.scene and not self.chapter):
            raise ValueError("Choose one event or a chapter with an optional scene.")
        return self


class Proposal(Strict):
    title: Label
    release_id: Key | None
    variant: Key = "main"
    revision: int = InputField(ge=0)
    perspective_revision: int = InputField(ge=0)
    point: Point
    alternative: Key | None = None
    selected: list[str] | None = InputField(default=None, max_length=5000)
    withdraw: list[Key] = InputField(default_factory=list, max_length=1000)


class Commit(Strict):
    proposal: Proposal
    confirmation: str = InputField(min_length=64, max_length=64)


class Confirm(Strict):
    confirmation: str = InputField(min_length=64, max_length=64)
