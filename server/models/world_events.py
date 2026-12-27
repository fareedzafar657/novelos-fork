"""Private scenario inputs. World clocks use a local Gregorian calendar with year zero."""

from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, model_validator
from sqlmodel import SQLModel, UniqueConstraint

from .base import fk, id_field, json_field


class WorldTimeline(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("project_id", "variant"),)
    id: str = id_field()
    project_id: str = fk("project")
    variant: str
    revision: int
    data: dict = json_field()
    perspectives: dict = json_field()
    perspective_revision: int = 0


def clock(value: str) -> datetime:
    # Shift by a full leap cycle. Python's datetime starts at 1.
    return datetime.fromisoformat(f"{int(value[:4]) + 400:04d}" + value[4:])


def valid(value: str) -> str:
    clock(value)
    return value


Stamp = Annotated[str, Field(pattern=r"^[0-8][0-9]{3}-\d\d-\d\dT\d\d:\d\d$"), AfterValidator(valid)]
Key = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,48}$")]
Label = Annotated[str, Field(min_length=1, max_length=240)]
Minutes = Annotated[int, Field(ge=0, le=5256000)]
Count = Annotated[float, Field(ge=0, le=1e9, allow_inf_nan=False)]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class Record(Strict):
    id: Key
    label: Label
    evidence: Label


class Event(Record):
    kind: Literal[
        "event",
        "birth",
        "departure",
        "arrival",
        "registration",
        "lesson",
        "deadline",
        "testimony",
        "delivery",
        "read",
        "use",
        "training",
        "interruption",
    ] = "event"
    earliest: Stamp | None = None
    latest: Stamp | None = None
    order: int = Field(default=0, ge=0)
    actor: Label | None = None
    birth: Key | None = None
    place: Key | None = None
    requires: list[Key] = Field(default_factory=list, max_length=32)
    alternatives: list[Key] = Field(default_factory=list, max_length=32)
    needed: int = Field(default=1, ge=1, le=32)
    about: Key | None = None
    chapter: Key | None = None
    scene: Key | None = None
    revision: int | None = Field(default=None, ge=0)

    @model_validator(mode="after")
    def bounds(self):
        if (
            len(set(self.alternatives)) != len(self.alternatives)
            or self.needed > max(1, len(self.alternatives))
            or set(self.alternatives).intersection(self.requires)
        ):
            raise ValueError("Choose enough distinct alternative events for the minimum.")
        if self.latest and (not self.earliest or self.latest < self.earliest):
            raise ValueError("Give an earliest date before the latest date.")
        if (self.chapter is None) != (self.revision is None) or (self.scene and not self.chapter):
            raise ValueError("A manuscript anchor needs a chapter ID and revision.")
        return self


class Historical(Record):
    since: Stamp | None = None
    until: Stamp | None = None

    @model_validator(mode="after")
    def era(self):
        if self.since and self.until and self.until <= self.since:
            raise ValueError("End of era must follow its start.")
        return self


class Place(Historical):
    kind: Literal["territory", "settlement", "landmark"] = "settlement"
    aliases: list[Label] = Field(default_factory=list, max_length=20)
    territory: Key | None = None


class Route(Historical):
    origin: Key
    destination: Key
    via: list[Key] = Field(default_factory=list, max_length=30)
    minimum: Minutes | None = None
    maximum: Minutes | None = None
    distance: Count | None = None
    slow: Count | None = None
    fast: Count | None = None
    rest: Minutes = 0
    gate_after: Minutes | None = None
    gate_latest: Minutes | None = None
    closes: Stamp | None = None
    reopens: Stamp | None = None

    @model_validator(mode="after")
    def ordered(self):
        if self.maximum is not None and (self.minimum is None or self.minimum > self.maximum):
            raise ValueError("Invalid travel duration bounds.")
        if self.slow is not None and self.fast is not None and self.slow > self.fast:
            raise ValueError("Minimum speed exceeds maximum speed.")
        if self.gate_latest is not None and (self.gate_after is None or self.gate_latest < self.gate_after):
            raise ValueError("Set the earliest checkpoint passage first.")
        if self.reopens and (not self.closes or self.reopens <= self.closes):
            raise ValueError("Reopening must follow closure.")
        if self.gate_after is not None and self.minimum is not None and self.gate_after > self.minimum + self.rest:
            raise ValueError("The checkpoint cannot follow arrival.")
        return self


class ExceptionRule(Strict):
    reason: Label
    evidence: Label
    scope: Literal["registration", "training", "access", "inheritance", "equipment", "resource", "recovery", "counter"]


class Journey(Record):
    departure: Key
    route: Key
    birth: Key | None = None
    registration: Key | None = None
    exam: Key | None = None
    lesson: Key | None = None
    attendance: Key | None = None
    courier: Minutes | None = None
    exception: ExceptionRule | None = None

    @model_validator(mode="after")
    def limited(self):
        if self.exception and (self.exception.scope != "registration" or not self.registration):
            raise ValueError("A journey exception must identify its registration requirement.")
        return self


class Skill(Record):
    training: Minutes | None = None
    access: Label | None = None
    inheritance: Label | None = None
    equipment: Label | None = None
    resource: Label | None = None
    cost: Count | None = None
    recovery: Minutes | None = None
    counters: list[Label] = Field(default_factory=list, max_length=32)

    @model_validator(mode="after")
    def named(self):
        if self.cost is not None and not self.resource:
            raise ValueError("Name the resource used by this rule.")
        return self


class Use(Record):
    event: Key
    skill: Key
    training: Key | None = None
    completed: Minutes | None = None
    interrupted: bool = False
    access: bool | None = None
    inheritance: bool | None = None
    equipment: bool | None = None
    available: Count | None = None
    previous: Key | None = None
    restored: Count = 0
    counter: Label | None = None
    exception: ExceptionRule | None = None

    @model_validator(mode="after")
    def scoped(self):
        if self.exception and self.exception.scope == "registration":
            raise ValueError("A registration exception belongs on a journey.")
        if (self.previous and self.available is not None) or (self.restored and not self.previous):
            raise ValueError("Use an opening balance or carry a previous balance forward with explicit recovery.")
        return self


class WorldTemplate(Strict):
    places: list[Place] = Field(default_factory=list, max_length=500)
    routes: list[Route] = Field(default_factory=list, max_length=500)
    skills: list[Skill] = Field(default_factory=list, max_length=500)

    @model_validator(mode="after")
    def distinct(self):
        for group in (self.places, self.routes, self.skills):
            if len({item.id for item in group}) != len(group):
                raise ValueError("Each historical record needs a unique ID. Use a new ID for another era.")
        return self


class World(WorldTemplate):
    events: list[Event] = Field(default_factory=list, max_length=1000)
    journeys: list[Journey] = Field(default_factory=list, max_length=300)
    uses: list[Use] = Field(default_factory=list, max_length=300)

    @model_validator(mode="after")
    def identities(self):
        for group in (self.events, self.journeys, self.uses):
            if len({item.id for item in group}) != len(group):
                raise ValueError("Each record needs a unique ID within its section.")
        return self
