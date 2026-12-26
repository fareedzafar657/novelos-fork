"""The authenticated studio is the single owner. A cast member is never the owner."""

from datetime import datetime

from sqlmodel import Field, SQLModel

from .base import created_field, fk, id_field, json_field


class ProjectAccess(SQLModel, table=True):
    id: str = id_field()
    project_id: str = Field(foreign_key="project.id", ondelete="CASCADE", unique=True)
    owner: str = "studio"
    revision: int = 1
    rules: dict = json_field()
    scenes: dict = json_field()


class Disclosure(SQLModel, table=True):
    """Owner-only decisions and deliveries. Never store prompts or returned prose here."""
    id: str = id_field()
    project_id: str = fk("project")
    revision: int
    operation: str
    recipient: str
    resources: list = json_field([])
    created_at: datetime = created_field()
