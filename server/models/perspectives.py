"""Author annotations. These records never establish world facts."""

from typing import Literal

from pydantic import Field, model_validator

from .world_events import Key, Label, Stamp, Strict

Setting = Literal["public", "private"]
Dimension = Literal["trust", "affection", "respect", "fear", "rivalry", "loyalty", "resentment", "obligation"]


class Version(Strict):
    variant: Key = "main"
    revision: int = Field(ge=0)
    timeline_revision: int = Field(ge=1)


class Lens(Version):
    event: Key
    speaker: Label
    listener: Label
    setting: Setting

    @model_validator(mode="after")
    def participants(self):
        if self.speaker == self.listener:
            raise ValueError("Choose two different participants.")
        return self


class Entry(Strict):
    id: Key
    event: Key
    observer: Label
    kind: Literal[
        "observation",
        "read",
        "testimony",
        "belief",
        "suspicion",
        "misinformation",
        "bluff",
        "assumption",
        "intention",
        "trait",
        "value",
        "motivation",
        "experience",
        "conflict",
        "behavior",
        "stress",
        "recovery",
        "growth",
        "regression",
        "relationship",
        "correction",
        "retraction",
    ]
    text: Label
    evidence: Label
    approved: bool = False
    scene_only: bool = False
    confidence: Literal["low", "medium", "high"] = "medium"
    trust: Literal["low", "medium", "high"] = "medium"
    source: Key | None = None
    replaces: Key | None = None
    until: Stamp | None = None
    audience: Label | None = None
    setting: Setting | None = None
    dimension: Dimension | None = None
    layer: Literal["hidden", "public", "perceived"] | None = None
    score: int | None = Field(default=None, ge=-5, le=5)

    @model_validator(mode="after")
    def shape(self):
        if self.scene_only and self.kind not in ("behavior", "conflict", "intention", "motivation", "assumption"):
            raise ValueError(
                "Use scene scope for temporary behavior, conflict, intentions, motives or assumptions."
            )
        if self.audience == self.observer:
            raise ValueError("Choose another listener.")
        if self.kind == "relationship":
            if not self.audience or not self.dimension or not self.layer or self.score is None or self.setting:
                raise ValueError("Specify both participants, dimension, layer and strength.")
        elif self.dimension or self.layer or self.score is not None:
            raise ValueError("Only relationships have dimensions.")
        if (self.kind == "testimony") != bool(self.source):
            raise ValueError("Testimony needs a specific disclosed observation or bluff.")
        if (self.kind == "stress") != bool(self.until):
            raise ValueError("Temporary stress needs a recovery time.")
        if (self.kind in ("retraction", "correction", "recovery", "growth", "regression")) != bool(self.replaces):
            raise ValueError("Identify the earlier record being changed.")
        return self


class Addition(Version):
    entry: Entry
