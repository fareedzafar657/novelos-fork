"""Project-scoped what-if previews, independent forks and recoverable discard."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from ..db import get_session
from ..models import Project, StoryBranch, WorldTimeline
from ..models.branches import Commit, Confirm, Proposal
from ..services import branch_books, retention
from ..services.release_review import digest
from .projects import get_project
from .universes import private

router = APIRouter(tags=["branches"], dependencies=[Depends(private)])
ROOT = "/projects/{pid}/branches"


def lock(s: Session, pid: str):
    s.execute(update(Project).where(col(Project.id) == pid).values(title=Project.title))
    return get_project(s, pid)


def stamp(s: Session, book: Project, branch: StoryBranch):
    timelines = s.exec(
        select(WorldTimeline).where(WorldTimeline.project_id == book.id).order_by(WorldTimeline.variant)
    ).all()
    return digest([branch.confirmation, branch_books.snapshot(s, book), [t.model_dump() for t in timelines]])


@router.get(ROOT)
def listing(pid: str, s: Session = Depends(get_session)):
    book = get_project(s, pid)
    parent = s.get(StoryBranch, pid)
    children = s.exec(
        select(StoryBranch, Project)
        .join(Project, col(Project.id) == StoryBranch.project_id)
        .where(StoryBranch.parent_id == pid)
    ).all()
    return {
        "release_id": branch_books.pin(s, pid),
        "origin": {
            "id": parent.parent_id,
            "proposal": parent.base["proposal"],
            "confirmation": stamp(s, book, parent),
        }
        if parent
        else None,
        "children": [
            {
                "id": p.id,
                "title": p.title,
                "point": b.base["proposal"]["point"],
                "release_id": b.base["proposal"]["release_id"],
            }
            for b, p in children
        ],
    }


@router.post(ROOT + "/preview")
def preview(pid: str, body: Proposal, s: Session = Depends(get_session)):
    return branch_books.prepare(s, get_project(s, pid), body)[0]


@router.post(ROOT, status_code=201)
def fork(pid: str, body: Commit, s: Session = Depends(get_session)):
    try:
        child = branch_books.create(s, lock(s, pid), body.proposal, body.confirmation)
        s.commit()
    except IntegrityError:
        s.rollback()
        raise HTTPException(409, "Already saved or inputs changed. Review branches.") from None
    return {"id": child}


def checked(s: Session, pid: str, body: Confirm):
    book = lock(s, pid)
    branch = s.get(StoryBranch, pid, with_for_update=True)
    if not branch or stamp(s, book, branch) != body.confirmation:
        raise HTTPException(409, "Branch changed. Review again.")
    return book, branch


@router.post(ROOT + "/detach", status_code=204)
def detach(pid: str, body: Confirm, s: Session = Depends(get_session)):
    book, branch = checked(s, pid, body)
    if branch_books.pin(s, book.id) != branch.base["proposal"]["release_id"]:
        raise HTTPException(409, "Restore the original release before detaching.")
    s.delete(branch)
    s.commit()


@router.post(ROOT + "/discard", status_code=204)
def discard(pid: str, body: Confirm, s: Session = Depends(get_session)):
    book, _ = checked(s, pid, body)
    retention.archive_project(s, book)


@router.get(ROOT + "/comparison")
def comparison(pid: str, s: Session = Depends(get_session)):
    branch = s.get(StoryBranch, pid)
    if not branch:
        raise HTTPException(404, "No branch ancestry.")
    return branch_books.comparison(s, branch)
