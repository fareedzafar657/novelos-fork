"""Authenticated, local owner recovery. Never expose these routes to reader links."""

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, Field
from sqlalchemy import delete, update
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from .. import events
from ..db import get_session
from ..models import ChapterVersion, DispatchAttempt, RetentionRecord
from ..services import retention as service


def private(response: Response):
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(prefix="/recovery", tags=["recovery"], dependencies=[Depends(private)])


class Confirm(BaseModel):
    confirmation: str = Field(min_length=64, max_length=64)


class Selection(BaseModel):
    scene: int | None = Field(default=None, ge=0)


def _item(s: Session, key: str, *, lock: bool = False) -> RetentionRecord:
    if lock:
        # Serialize purge and restore before reading their inputs on either database.
        s.execute(update(RetentionRecord).where(col(RetentionRecord.id) == key)
                  .values(kind=RetentionRecord.kind))
    row = s.get(RetentionRecord, key)
    if not row or row.kind not in service.ITEMS:
        raise HTTPException(404, "Recycle bin item unavailable.")
    return row


@router.get("")
def listing(s: Session = Depends(get_session)) -> dict:
    config = service.policy(s)
    rows = s.exec(select(RetentionRecord).where(col(RetentionRecord.kind).in_(service.ITEMS))
                  .order_by(col(RetentionRecord.created_at).desc()))
    return {"policy": config, "items": [service.summary(s, r, config) for r in rows]}


@router.put("/policy")
def configure(body: service.Policy, s: Session = Depends(get_session)) -> service.Policy:
    row = s.get(RetentionRecord, "policy") or RetentionRecord(id="policy", project_id="", kind="policy")
    row.payload = body.model_dump()
    s.add(row)
    s.commit()
    return body


@router.get("/cleanup")
def cleanup_preview(s: Session = Depends(get_session)) -> dict:
    ids = service.cleanup_candidates(s)
    return {"confirmation": service.token(ids), **{key: len(values) for key, values in ids.items()}}


@router.post("/cleanup", status_code=204)
def clean(body: Confirm, s: Session = Depends(get_session)):
    ids = service.cleanup_candidates(s)
    if service.token(ids) != body.confirmation:
        raise HTTPException(409, "Cleanup candidates changed. Preview again.")
    for kind, model in (("snapshots", ChapterVersion), ("logs", DispatchAttempt)):
        for start in range(0, len(ids[kind]), 500):
            s.execute(delete(model).where(col(model.id).in_(ids[kind][start:start + 500])))
    s.commit()


@router.get("/{key}")
def preview(key: str, s: Session = Depends(get_session)) -> dict:
    return service.preview(s, _item(s, key))


@router.post("/{key}/restore")
def restore(key: str, body: Selection, s: Session = Depends(get_session)) -> dict:
    try:
        result = service.restore(s, _item(s, key, lock=True), body.scene)
    except IntegrityError as exc:
        raise HTTPException(409, "Book changed. Refresh before restoring.") from exc
    events.publish(result["project_id"], "chapter.updated", {"restored": True})
    return result


@router.post("/{key}/purge", status_code=204)
def purge(key: str, body: Confirm, s: Session = Depends(get_session)):
    service.purge(s, _item(s, key, lock=True), body.confirmation)
