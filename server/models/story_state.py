"""Private author workspace. No foreign key from the shared library into a story."""

from sqlmodel import Field, SQLModel

from .base import fk, id_field, json_field


class StoryRecord(SQLModel, table=True):
    id: str = id_field()
    project_id: str = fk("project")
    memory_id: str | None = Field(default=None, foreign_key="memory.id", ondelete="CASCADE", index=True)
    data: dict = json_field()


class StoryPolicy(SQLModel, table=True):
    project_id: str = Field(primary_key=True, foreign_key="project.id", ondelete="CASCADE")
    settings: dict = json_field()


class FindingReview(SQLModel, table=True):
    """Book-private review history, never a shared claim or an agent instruction."""
    id: str = Field(primary_key=True)
    project_id: str = fk("project")
    history: list = json_field([])
