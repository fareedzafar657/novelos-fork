"""Private source receipts and content-addressed managed copies."""

from datetime import datetime

from sqlmodel import Field, SQLModel

from .base import created_field, id_field, json_field


class SourceAsset(SQLModel, table=True):
    digest: str = Field(primary_key=True, max_length=64)
    content: bytes


class SourceReceipt(SQLModel, table=True):
    id: str = id_field()
    # Namespaced owner survives project recycling until permanent purge.
    scope: str = Field(index=True)
    details: dict = json_field()
    fingerprint: str
    asset: str | None = Field(default=None, foreign_key="sourceasset.digest", index=True)
    created_at: datetime = created_field()
