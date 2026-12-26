"""Workspace libraries. A book pins an immutable release or has no membership."""

from datetime import datetime

from sqlmodel import Field, SQLModel, UniqueConstraint

from .base import created_field, id_field, json_field


class Universe(SQLModel, table=True):
    id: str = id_field()
    created_at: datetime = created_field()


class UniverseRelease(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("universe_id", "number"),)

    id: str = id_field()
    universe_id: str = Field(foreign_key="universe.id")
    number: int
    config: dict = json_field()
    created_at: datetime = created_field()


class UniverseMembership(SQLModel, table=True):
    id: str = id_field()
    project_id: str = Field(foreign_key="project.id", ondelete="CASCADE", unique=True)
    release_id: str = Field(foreign_key="universerelease.id", index=True)
    created_at: datetime = created_field()
