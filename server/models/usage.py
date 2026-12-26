"""Owner-scoped dispatch configuration and content-free reservation journal."""

from datetime import datetime

from sqlmodel import Field, SQLModel

from .base import created_field, id_field, json_field


class DispatchConfig(SQLModel, table=True):
    scope: str = Field(primary_key=True)
    revision: int = 0
    rules: dict = json_field()


class DispatchAttempt(SQLModel, table=True):
    id: str = id_field()
    scope: str = Field(index=True)
    created_at: datetime = created_field()
    status: str
    detail: dict = json_field()
