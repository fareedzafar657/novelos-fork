"""Local receipts are private and survive a source book being detached or recycled."""

from datetime import datetime

from pydantic import Field as Input
from pydantic import model_validator
from sqlmodel import Field, SQLModel

from .base import created_field, fk, id_field, json_field
from .world_events import Key, Strict


class MergeGroup(SQLModel, table=True):
    id: str = id_field()
    project_id: str = fk("project")
    confirmation: str = Field(unique=True)
    created_at: datetime = created_field()
    undone: bool = False
    data: dict = json_field()


class Selection(Strict):
    sources: list[Key] = Input(min_length=1, max_length=8)
    selected: list[str] = Input(default_factory=list, max_length=1000)
    adaptations: dict[str, str] = Input(default_factory=dict, max_length=100)

    @model_validator(mode="after")
    def distinct(self):
        if len(set(self.sources)) != len(self.sources) or len(set(self.selected)) != len(self.selected):
            raise ValueError("Duplicate branch or selection.")
        if set(self.adaptations) - set(self.selected) or any(
            not v.strip() or len(v) > 32000 or "\x00" in v for v in self.adaptations.values()
        ):
            raise ValueError("Adapt a selected passage using up to 32,000 characters.")
        return self


class Approval(Strict):
    selection: Selection
    confirmation: str = Input(min_length=64, max_length=64)
