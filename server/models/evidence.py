"""Local evidence. Manifests contain references, never source text."""

from sqlmodel import Field, SQLModel

from .base import id_field, json_field


class EvidenceClaim(SQLModel, table=True):
    id: str = id_field()
    receipt_id: str = Field(foreign_key="sourcereceipt.id", ondelete="CASCADE", index=True)
    translation_id: str | None = Field(default=None, foreign_key="translation.id", ondelete="CASCADE", index=True)
    assertion: dict = json_field()
    decisions: list = json_field([])


class ReviewPolicy(SQLModel, table=True):
    universe_id: str = Field(primary_key=True, foreign_key="universe.id")
    revision: int
    settings: dict = json_field()


class EvidenceManifest(SQLModel, table=True):
    release_id: str = Field(primary_key=True, foreign_key="universerelease.id")
    data: dict = json_field()


class BookReview(SQLModel, table=True):
    project_id: str = Field(primary_key=True, foreign_key="project.id", ondelete="CASCADE")
    preferences: dict = json_field()
