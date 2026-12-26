"""Author-defined structure is data. Only the release snapshot needs a table."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, FiniteFloat
from sqlmodel import Field as ColumnField
from sqlmodel import SQLModel

from .base import json_field


class UniverseSnapshot(SQLModel, table=True):
    release_id: str = ColumnField(primary_key=True, foreign_key="universerelease.id")
    records: list = json_field([])


class UniverseRuleSet(SQLModel, table=True):
    release_id: str = ColumnField(primary_key=True, foreign_key="universerelease.id")
    rules: list = json_field([])


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


Key = Annotated[str, Field(pattern=r"^[A-Za-z][A-Za-z0-9_-]{0,47}$")]
Name = Annotated[str, Field(min_length=1, max_length=120)]
Text = Annotated[str, Field(min_length=1, max_length=1000)]
Value = bool | FiniteFloat | Text


class Formula(Strict):
    left: Key
    op: Literal["+", "-", "*", "/"]
    right: Key


class Condition(Strict):
    field: Key
    equals: Value


class Attribute(Strict):
    key: Key
    name: Name
    description: str = Field(default="", max_length=500)
    kind: Literal["text", "number", "boolean", "reference"]
    required: bool = False
    target: Key | None = None
    minimum: FiniteFloat | None = None
    maximum: FiniteFloat | None = None
    formula: Formula | None = None
    when: Condition | None = None


class Category(Strict):
    key: Key
    name: Name
    description: str = Field(default="", max_length=500)
    parent: Key | None = None
    fields: list[Attribute] = Field(default_factory=list, max_length=64)


class Structure(Strict):
    categories: list[Category] = Field(default_factory=list, max_length=40)


class Record(Strict):
    key: Key
    name: Name
    category: Key
    values: dict[Key, Value] = Field(default_factory=dict, max_length=128)
    evidence: dict[Key, Text] = Field(default_factory=dict, max_length=128)


class Mapping(Strict):
    record: Key
    source: Key
    target: Key


class Proposal(Strict):
    structure: Structure
    records: list[Record] = Field(max_length=500)
    mappings: list[Mapping] = Field(default_factory=list, max_length=1000)
