"""Acquire the chapter write lock with one compare-and-swap, before any side effects."""

from __future__ import annotations

import hashlib
import json

from fastapi import HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import update
from sqlalchemy.orm.attributes import set_committed_value
from sqlmodel import Session, col

from ..models import Chapter
from ..models.base import now


class WriteGuard(BaseModel):
    chapter_id: str | None = None
    expected_revision: int | None = Field(default=None, ge=0)
    operation_id: str | None = Field(default=None, min_length=1, max_length=128)


def receipt(operation: str, action: str, data: dict) -> str:
    payload = json.dumps([operation, action, data], sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(payload.encode()).hexdigest()


def claim(session: Session, ch: Chapter, *, revision: int, number: int,
          expected_text: str | None = None, token: str | None = None, snapshot: bool = False) -> bool:
    """Caller commits the guard, text, history and job checkpoint in the same transaction."""
    stmt = update(Chapter).where(col(Chapter.id) == ch.id, col(Chapter.project_id) == ch.project_id,
                                 col(Chapter.number) == number, col(Chapter.revision) == revision)
    if expected_text is not None:
        stmt = stmt.where(col(Chapter.text) == expected_text)
    values: dict[str, object] = {"revision": revision} if snapshot else {
        "revision": revision + 1, "last_write": token, "updated_at": now(),
    }
    with session.no_autoflush:
        result = session.execute(stmt.values(**values).execution_options(synchronize_session=False))
    if result.rowcount != 1:  # type: ignore[attr-defined]
        return False
    for key, value in values.items():
        set_committed_value(ch, key, value)
    return True


def guard(session: Session, ch: Chapter, request: WriteGuard | None, action: str,
          *, snapshot: bool = False) -> bool:
    """True for a new write, False for the last acknowledged request being replayed.

    Legacy callers without a precondition still compare against their request-time read.
    """
    request = request or WriteGuard()
    expected = request.expected_revision
    if request.operation_id and (expected is None or not request.chapter_id):
        raise HTTPException(422, "An operation requires a chapter ID and expected revision.")
    if request.chapter_id is not None and request.chapter_id != ch.id:
        raise HTTPException(409, "Chapter moved. Reopen it before saving.")
    token = receipt(request.operation_id, action, request.model_dump(exclude_unset=True)) if request.operation_id else None
    if token and token == ch.last_write and expected == ch.revision - 1:
        return False
    if (expected is not None and expected != ch.revision) or not claim(
        session, ch, revision=ch.revision, number=ch.number, snapshot=snapshot, token=token
    ):
        raise HTTPException(409, "Chapter changed. Compare your draft with the saved revision.")
    return True
