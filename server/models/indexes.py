"""Disposable per-book indexes. Text is resolved from current authorized records."""

from datetime import datetime

from sqlmodel import SQLModel, UniqueConstraint

from .base import created_field, fk, id_field, json_field


class IndexGeneration(SQLModel, table=True):
    id: str = id_field()
    project_id: str = fk("project")
    kind: str
    status: str = "building"
    profile: dict = json_field()
    progress: dict = json_field()
    created_at: datetime = created_field()


class IndexVector(SQLModel, table=True):
    __table_args__ = (UniqueConstraint("generation_id", "fingerprint"),)

    id: str = id_field()
    project_id: str = fk("project")
    generation_id: str = fk("indexgeneration")
    fingerprint: str
    values: list = json_field([])
