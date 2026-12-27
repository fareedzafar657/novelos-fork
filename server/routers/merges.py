"""Owner-only selection and reversible merge receipts. Previews have no side effects."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from .. import events
from ..db import get_session
from ..models import MergeGroup
from ..models.branches import Confirm
from ..models.merges import Approval, Selection
from ..services import narrative_merge as merge
from .branches import lock
from .projects import get_project
from .universes import private

router = APIRouter(tags=["merges"], dependencies=[Depends(private)])
ROOT = "/projects/{pid}/merges"


@router.get(ROOT)
def history(pid: str, s: Session = Depends(get_session)):
    get_project(s, pid)
    groups = s.exec(
        select(MergeGroup).where(MergeGroup.project_id == pid).order_by(col(MergeGroup.created_at).desc())
    )
    return [
        {
            "id": g.id,
            "at": g.created_at,
            "undone": g.undone,
            "variant": g.data["variant"],
            "selected": g.data["selection"]["selected"],
        }
        for g in groups
    ]


@router.post(ROOT + "/preview")
def preview(pid: str, body: Selection, s: Session = Depends(get_session)):
    return merge.prepare(s, get_project(s, pid), body).result()


def commit(s: Session, plan: merge.Plan, token: str, group: MergeGroup | None = None):
    key = merge.write(s, plan, token, group)
    updates = [{"id": cid, "number": plan.chapters[cid].number} for cid in plan.manuscripts]
    pid = plan.project.id
    try:
        s.commit()
    except IntegrityError:
        s.rollback()
        raise HTTPException(409, "Already merged or timeline changed.") from None
    for update in updates:
        events.publish(pid, "chapter.updated", update)
    events.publish(pid, "project.updated", {"id": pid})
    return {"id": key, "warnings": plan.warnings}


@router.post(ROOT)
def apply(pid: str, body: Approval, s: Session = Depends(get_session)):
    project = lock(s, pid)
    previous = s.exec(
        select(MergeGroup).where(MergeGroup.confirmation == body.confirmation, MergeGroup.project_id == pid)
    ).first()
    if previous:
        if previous.undone or previous.data["selection"] != body.selection.model_dump():
            raise HTTPException(409, "Approval no longer valid.")
        return {"id": previous.id, "warnings": []}
    return commit(s, merge.prepare(s, project, body.selection), body.confirmation)


def receipt(s: Session, pid: str, key: str):
    group = s.get(MergeGroup, key, with_for_update=True)
    if not group or group.project_id != pid:
        raise HTTPException(404, "Merge group unavailable.")
    return group


@router.post(ROOT + "/{key}/preview")
def reverse_preview(pid: str, key: str, s: Session = Depends(get_session)):
    return merge.inverse(s, get_project(s, pid), receipt(s, pid, key)).result()


@router.post(ROOT + "/{key}/undo")
def undo(pid: str, key: str, body: Confirm, s: Session = Depends(get_session)):
    project = lock(s, pid)
    group = receipt(s, pid, key)
    return commit(s, merge.inverse(s, project, group), body.confirmation, group)
