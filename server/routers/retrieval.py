"""Book-scoped search and author-controlled embedding generations."""

from typing import Literal

from fastapi import APIRouter, Depends
from sqlmodel import Session

from ..db import get_session
from ..services import access, index_jobs, retrieval
from ..services.release_review import Strict
from .universes import private

router = APIRouter(prefix="/projects/{pid}/retrieval", tags=["retrieval"], dependencies=[Depends(private)])


@router.post("/search")
def search(pid: str, data: retrieval.Query, s: Session = Depends(get_session)):
    return retrieval.search(s, pid, data)


@router.get("/indexes")
def status(pid: str, s: Session = Depends(get_session)):
    access.legacy_only(s, pid)
    return [index_jobs.describe(g) for g in index_jobs.generations(s, pid)]


@router.post("/indexes", status_code=202)
def build(pid: str, data: retrieval.Profile, s: Session = Depends(get_session)):
    return index_jobs.build(s, pid, data)


class Command(Strict):
    action: Literal["pause", "cancel", "resume", "rollback"]


@router.post("/indexes/{key}")
def manage(pid: str, key: str, data: Command, s: Session = Depends(get_session)):
    return index_jobs.control(s, pid, key, data.action)
