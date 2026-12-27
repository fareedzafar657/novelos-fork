"""Studio-only configuration libraries. Linking never copies book content into a library."""

import unicodedata
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, func, select

from .. import events
from ..db import get_session
from ..models import Chapter, CodexEntry, Project, Universe, UniverseMembership, UniverseRelease
from ..models.universe_schema import Structure, UniverseRuleSet, UniverseSnapshot
from ..models.world_events import WorldTemplate
from ..services import release_review
from ..services.schema_changes import compile_structure
from .projects import get_project


def private(response: Response):
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(tags=["universes"], dependencies=[Depends(private)])


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, strict=True)


def _key(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


class Alias(Input):
    alias: str = Field(min_length=1, max_length=120)
    target: str = Field(min_length=1, max_length=160)


class Template(Input):
    format_version: Literal[1]
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=2000)
    structure: Structure | None = None
    world: WorldTemplate | None = None
    aliases: list[Alias] = Field(default_factory=list, max_length=200)

    @model_validator(mode="after")
    def unambiguous(self):
        if self.structure:
            compile_structure(self.structure)
        if len({_key(row.alias) for row in self.aliases}) != len(self.aliases):
            raise ValueError("Use each alias only once in this configuration.")
        return self


class Revision(Input):
    base_release_id: str
    config: Template


class Change(Input):
    release_id: str | None = Field(max_length=32)


class Approval(Change):
    confirmation: str = Field(min_length=64, max_length=64)


def _release(s: Session, key: str) -> UniverseRelease:
    row = s.get(UniverseRelease, key)
    if row is None:
        raise HTTPException(404, "Universe release not found.")
    return row


def _commit(s: Session) -> None:
    try:
        s.commit()
    except IntegrityError as exc:
        s.rollback()
        raise HTTPException(409, "The library or book link changed. Refresh and review again.") from exc


@router.get("/universes")
def libraries(s: Session = Depends(get_session)) -> list[dict]:
    rows = s.exec(select(UniverseRelease).order_by(col(UniverseRelease.created_at).desc(),
                                                   col(UniverseRelease.number).desc()))
    return [{"id": r.id, "universe_id": r.universe_id, "number": r.number, "name": r.config["name"]}
            for r in rows]


@router.get("/universes/releases/{key}")
def read_release(key: str, s: Session = Depends(get_session)) -> UniverseRelease:
    return _release(s, key)


@router.post("/universes/validate", response_model_exclude_none=True)
def validate_template(config: Template) -> Template:
    """Normalize imported configuration for editing without persisting it."""
    return config


@router.post("/universes", status_code=201)
def create(config: Template, s: Session = Depends(get_session)) -> UniverseRelease:
    library = Universe()
    s.add(library)
    s.flush()
    row = UniverseRelease(universe_id=library.id, number=1, config=config.model_dump(exclude_none=True))
    s.add(row)
    _commit(s)
    s.refresh(row)
    return row


@router.post("/universes/{uid}/releases", status_code=201)
def revise(uid: str, body: Revision, s: Session = Depends(get_session)) -> UniverseRelease:
    current = s.exec(select(UniverseRelease).where(UniverseRelease.universe_id == uid)
                     .order_by(col(UniverseRelease.number).desc())).first()
    if not current:
        raise HTTPException(404, "Universe not found.")
    if current.id != body.base_release_id:
        raise HTTPException(409, "A newer release exists. Review it before saving.")
    config = body.config.model_dump(exclude_none=True)
    if config.get("structure") != current.config.get("structure"):
        raise HTTPException(409, "Preview structure changes in the structure editor.")
    return publish(s, current, config, snapshot(s, current.id))


def snapshot(s: Session, key: str) -> list:
    saved = s.get(UniverseSnapshot, key)
    return saved.records if saved else []


def publish(s: Session, current: UniverseRelease, config: dict, records: list,
            rules: list | None = None, *, evidence: dict | None = None) -> UniverseRelease:
    if rules is None:
        previous = s.get(UniverseRuleSet, current.id)
        rules = previous.rules if previous else []
    row = UniverseRelease(universe_id=current.universe_id, number=current.number + 1, config=config)
    s.add(row)
    try:
        s.flush()
    except IntegrityError as exc:
        s.rollback()
        raise HTTPException(409, "A newer release exists. Review it before saving.") from exc
    if records:
        s.add(UniverseSnapshot(release_id=row.id, records=records))
    if rules:
        s.add(UniverseRuleSet(release_id=row.id, rules=rules))
    affected = release_review.attach(s, current, row, rules, evidence)
    _commit(s)
    s.refresh(row)
    for pid in affected:
        events.publish(pid, "project.updated", {"id": pid, "library_release": row.id})
    return row


def _membership(s: Session, pid: str) -> UniverseMembership | None:
    return s.exec(select(UniverseMembership).where(UniverseMembership.project_id == pid)).first()


class Lookup(Input):
    alias: str = Field(min_length=1, max_length=120)


@router.post("/projects/{pid}/universe/resolve")
def resolve(pid: str, body: Lookup, s: Session = Depends(get_session)) -> dict:
    get_project(s, pid)
    link = _membership(s, pid)
    if not link:
        raise HTTPException(404, "Standalone book.")
    release = _release(s, link.release_id)
    key = _key(body.alias)
    match = next((a["target"] for a in release.config["aliases"] if _key(a["alias"]) == key), None)
    return {"release_id": release.id, "target": match}


def _preview(s: Session, pid: str, requested: str | None) -> dict:
    book = get_project(s, pid)
    link = s.exec(select(UniverseMembership).where(UniverseMembership.project_id == pid).with_for_update()).first()
    old = _release(s, link.release_id) if link else None
    new = _release(s, requested) if requested is not None else None
    if old and new and old.universe_id != new.universe_id:
        raise HTTPException(409, "Unlink the current universe before linking another.")
    if (old.id if old else None) == requested:
        raise HTTPException(409, "This book already has that setting.")

    def label(row: UniverseRelease | None):
        return f"{row.config['name']} \u00b7 v{row.number}" if row else "Standalone"

    info = {
        "project_id": pid, "title": book.title, "updated_at": book.updated_at.isoformat(),
        "membership_id": link.id if link else None, "release_id": requested,
        "before": label(old), "after": label(new),
        "chapters": s.exec(select(func.count()).select_from(Chapter).where(Chapter.project_id == pid)).one(),
        "entries": s.exec(select(func.count()).select_from(CodexEntry).where(CodexEntry.project_id == pid)).one(),
    }
    prefs = release_review.preferences(s, pid, old.universe_id) if old else {}
    return {**info, "confirmation": release_review.digest([info, old.id if old else None, prefs])}


@router.post("/projects/{pid}/universe/preview")
def preview(pid: str, body: Change, s: Session = Depends(get_session)) -> dict:
    return _preview(s, pid, body.release_id)


@router.put("/projects/{pid}/universe")
def apply(pid: str, body: Approval, s: Session = Depends(get_session)) -> dict:
    # Serialize decisions for this book on SQLite and PostgreSQL, then re-read the preview.
    s.execute(update(Project).where(col(Project.id) == pid).values(title=Project.title))
    info = _preview(s, pid, body.release_id)
    if info["confirmation"] != body.confirmation:
        raise HTTPException(409, "The book or its link changed. Preview again.")
    link = _membership(s, pid)
    if link:
        release_review.relink(s, pid, _release(s, link.release_id), body.release_id)
        s.delete(link)
        s.flush()
    if body.release_id is not None:
        s.add(UniverseMembership(project_id=pid, release_id=body.release_id))
    _commit(s)
    events.publish(pid, "project.updated", {"id": pid})
    return info
