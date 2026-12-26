"""Local recovery records deliberately survive deletion of their parent book."""

from datetime import datetime

from sqlmodel import Field, SQLModel

from .base import created_field, id_field, json_field


class RetentionRecord(SQLModel, table=True):
    id: str = id_field()
    project_id: str = Field(index=True)
    kind: str = Field(index=True)
    created_at: datetime = created_field()
    payload: dict = json_field()
