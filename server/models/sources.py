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


class VisualReview(SQLModel, table=True):
    receipt_id: str = Field(primary_key=True, foreign_key="sourcereceipt.id", ondelete="CASCADE")
    revision: int
    history: list = json_field([])


class SourcePreview(SQLModel, table=True):
    receipt_id: str = Field(primary_key=True, foreign_key="sourcereceipt.id", ondelete="CASCADE")
    result: dict = json_field()
    created_at: datetime = created_field()


class ReadingShelf(SQLModel, table=True):
    """Private author annotations for exactly one book-owned reading receipt."""

    receipt_id: str = Field(primary_key=True, foreign_key="sourcereceipt.id", ondelete="CASCADE")
    revision: int
    cutoff: int
    analysis: bool
    transfer: bool
    notes: list = json_field([])
