"""Private language settings and immutable, non-published translation alternatives."""

from datetime import datetime
from typing import Annotated

from pydantic import Field as Input
from sqlmodel import Field, SQLModel

from .base import created_field, id_field, json_field

Language = Annotated[str, Input(pattern=r"^[a-zA-Z]{2,8}(-[a-zA-Z0-9]{1,8}){0,3}$")]


class LanguageProfile(SQLModel, table=True):
    scope: str = Field(primary_key=True)
    revision: int
    config: dict = json_field()


class Translation(SQLModel, table=True):
    id: str = id_field()
    scope: str = Field(index=True)
    # Chapter IDs survive recycling. Permanent purge removes dependent records.
    chapter_key: str = Field(default="", index=True)
    receipt_id: str | None = Field(default=None, foreign_key="sourcereceipt.id", ondelete="CASCADE", index=True)
    reference_id: str | None = Field(default=None, foreign_key="sourcereceipt.id", ondelete="CASCADE", index=True)
    detail: dict = json_field()
    created_at: datetime = created_field()
