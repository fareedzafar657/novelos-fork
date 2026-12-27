"""Owner-only review configuration and current coverage."""

from typing import Literal

from pydantic import Field
from sqlmodel import Field as ColumnField
from sqlmodel import SQLModel

from .base import json_field
from .world_events import Key, Label, Strict


class ManuscriptReview(SQLModel, table=True):
    project_id: str = ColumnField(primary_key=True, foreign_key="project.id", ondelete="CASCADE")
    serial: int = 0
    state: dict = json_field()


Check = Literal["continuity", "dialogue", "pacing", "emotion", "setup", "payoff", "style"]
Trigger = Literal["manual", "realtime", "scheduled", "background", "scene", "chapter", "preview"]


class Rule(Strict):
    enabled: bool = True
    sensitivity: Literal["low", "normal", "high"] = "normal"
    triggers: list[Trigger] = Field(default=["manual"], max_length=7)
    seconds: int = Field(default=60, ge=1, le=604800)


class Turn(Strict):
    chapter: Key
    revision: int = Field(ge=0)
    paragraph: int = Field(ge=1)
    speaker: Label
    listener: Label
    era: Label
    setting: Literal["public", "private", "thought"]
    intent: str = Field(default="", max_length=240)
    baseline: bool = False


class Config(Strict):
    serial: int = Field(ge=0)
    rules: dict[Check, Rule]
    turns: list[Turn] = Field(default_factory=list, max_length=500)


class Request(Strict):
    trigger: Trigger
    chapter: Key | None = None
    revision: int | None = None
    scene: int = Field(default=1, ge=1)
    start: int = Field(default=0, ge=0)
    end: int = Field(default=0, ge=0)
    proposal: str = Field(default="", max_length=200000)


Preference = Literal["A", "B", "tie"]
Criterion = Literal["voice", "motivation", "emotion", "dialogue", "pacing", "setup", "payoff"]


class Choice(Strict):
    versions: list[Key] = Field(min_length=2, max_length=2)
    preference: Preference
    reason: Label
    edits: str = Field(max_length=2000)
    criteria: dict[Criterion, Preference] = Field(default_factory=dict)
    setting: Literal["public", "private"] | None = None
    phase: Literal["before", "after"] | None = None
    false_alarms: int | None = Field(default=None, ge=0)
    editing_seconds: int | None = Field(default=None, ge=0)
