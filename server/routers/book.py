"""The manuscript: chapters, versions, Codex, plot threads, continuity, the sample book."""

from __future__ import annotations

import re
from datetime import timedelta
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import delete as sa_delete
from sqlalchemy.orm import defer
from sqlmodel import Session, col, or_, select

from .. import events
from ..agents import reflect
from ..db import get_session
from ..models import (
    Agent,
    Chapter,
    ChapterVersion,
    CodexEntry,
    CodexLink,
    ContinuityExemption,
    Memory,
    PlotThread,
    Project,
)
from ..models.authorship import Classification, Edit, Undo
from ..models.base import now
from ..models.suggest_extra import Suggestion
from ..services import access, draft_plan, retention, span_origins, story_evidence, writing_modes
from ..services import book as svc
from ..services.continuity import continuity_findings
from ..services.revisions import WriteGuard, guard, receipt
from .projects import ProjectOut, get_project
from .projects import _out as project_out
from .universes import private

router = APIRouter(tags=["book"])
P = "/projects/{project_id}"


def _touch(session: Session, project_id: str) -> None:
    p = session.get(Project, project_id)
    if p:
        p.updated_at = now()
        session.add(p)


# ===================================================================== chapters

class ChapterRow(BaseModel):
    id: str
    revision: int
    number: int
    title: str
    act: int
    pov: str
    status: str
    synopsis: str
    beats: list
    word_count: int
    target_words: int
    assigned_agent_id: str | None
    assigned_agent_name: str | None = None
    updated_at: str


class ChapterOut(ChapterRow):
    text: str
    doc: dict


class ChapterIn(BaseModel):
    title: str = ""
    act: int | None = None
    pov: str = ""
    status: str = "planned"
    synopsis: str = ""
    beats: list = []
    target_words: int = 3000
    text: str = ""


class ChapterPatch(WriteGuard):
    edits: list[Edit] | None = None
    preserve_previous: bool = False
    title: str | None = None
    act: int | None = None
    pov: str | None = None
    status: str | None = None
    synopsis: str | None = None
    beats: list | None = None
    target_words: int | None = None
    text: str | None = None
    doc: dict | None = None
    assigned_agent_id: str | None = None


class ReorderIn(BaseModel):
    order: list[str]  # chapter ids in their new order


def _row(c: Chapter, agent_names: dict[str, str], full: bool = False):
    base: dict[str, Any] = {"id": c.id, "revision": c.revision, "number": c.number, "title": c.title, "act": c.act, "pov": c.pov,
                            "status": c.status, "synopsis": c.synopsis, "beats": c.beats or [],
                            "word_count": c.word_count, "target_words": c.target_words,
                            "assigned_agent_id": c.assigned_agent_id,
                            "assigned_agent_name": agent_names.get(c.assigned_agent_id or ""),
                            "updated_at": c.updated_at.isoformat()}
    return ChapterOut(**base, text=c.text, doc=c.doc or {}) if full else ChapterRow(**base)


def _agent_names(session: Session, project_id: str) -> dict[str, str]:
    return {a.id: a.name for a in session.exec(select(Agent).where(Agent.project_id == project_id)).all()}


def _chapter(session: Session, project_id: str, n: int) -> Chapter:
    c = session.exec(select(Chapter).where(Chapter.project_id == project_id, Chapter.number == n)).first()
    if not c:
        raise HTTPException(404, "Chapter not found")
    return c


def _chapters(session: Session, project_id: str) -> list[Chapter]:
    return list(session.exec(select(Chapter).where(col(Chapter.project_id) == project_id).order_by(col(Chapter.number))).all())


def _discard_suggestions(session: Session, c: Chapter) -> None:
    # These anchors are number-based. Never attach them to a different chapter.
    session.exec(sa_delete(Suggestion).where(col(Suggestion.project_id) == c.project_id,
                                             col(Suggestion.chapter) == c.number,
                                             col(Suggestion.status) == "open"))


def _renumber(session: Session, ordered: list[Chapter]) -> None:
    """Two passes so the (project_id, number) unique constraint never collides."""
    retention.renumber_links(session, ordered)
    for i, c in enumerate(ordered):
        if c.number != i + 1:
            guard(session, c, None, "move")
            _discard_suggestions(session, c)
        c.number = -(i + 1)
        session.add(c)
    session.flush()
    for i, c in enumerate(ordered):
        c.number = i + 1
        session.add(c)
    session.flush()


@router.get(P + "/chapters", response_model=list[ChapterRow])
def list_chapters(project_id: str, session: Session = Depends(get_session)):
    get_project(session, project_id)
    names = _agent_names(session, project_id)
    # The list never shows prose: leave the text and editor document out of the query.
    rows = session.exec(select(Chapter).where(Chapter.project_id == project_id)
                        .options(defer(Chapter.text), defer(Chapter.doc))  # type: ignore[arg-type]  # SQLModel types fields as plain values; defer takes the mapped attribute
                        .order_by(col(Chapter.number))).all()
    return [_row(c, names) for c in rows]


@router.post(P + "/chapters", response_model=ChapterOut, status_code=201)
def create_chapter(project_id: str, body: ChapterIn, session: Session = Depends(get_session)):
    get_project(session, project_id)
    last = session.exec(select(Chapter).where(Chapter.project_id == project_id)
                        .order_by(col(Chapter.number).desc())).first()
    data = body.model_dump()
    data["act"] = data["act"] or (last.act if last else 1)
    c = Chapter(project_id=project_id, number=(last.number + 1) if last else 1,
                origins=span_origins.single(body.text, "human", "manual"),
                word_count=svc.word_count(body.text), **data)
    session.add(c)
    story_evidence.scan(session, c)
    _touch(session, project_id)
    session.commit()
    session.refresh(c)
    events.publish(project_id, "chapter.updated", {"number": c.number, "id": c.id})
    return _row(c, _agent_names(session, project_id), full=True)


@router.get(P + "/chapters/{n}", response_model=ChapterOut)
def read_chapter(project_id: str, n: int, session: Session = Depends(get_session)):
    return _row(_chapter(session, project_id, n), _agent_names(session, project_id), full=True)


WRITING = P + "/chapters/{n}/writing"


@router.get(WRITING + "/origins", dependencies=[Depends(private)])
def origins(project_id: str, n: int, session: Session = Depends(get_session)):
    ch = _chapter(session, project_id, n)
    revisions = {c.id: c.revision for c in session.exec(select(Chapter).where(Chapter.project_id == project_id))}
    return {**span_origins.report(ch), "revisions": revisions, "chapter_id": ch.id}


@router.post(WRITING + "/origins", response_model=ChapterOut, dependencies=[Depends(private)])
def classify(project_id: str, n: int, body: Classification, session: Session = Depends(get_session)):
    ch = _chapter(session, project_id, n)
    for target in span_origins.classify(session, project_id, ch, body):
        events.publish(project_id, "chapter.updated", {"number": target.number, "id": target.id})
    return _row(ch, _agent_names(session, project_id), full=True)


@router.post(WRITING + "/undo", response_model=ChapterOut, dependencies=[Depends(private)])
def undo_proposal(project_id: str, n: int, body: Undo, session: Session = Depends(get_session)):
    ch = _chapter(session, project_id, n)
    text, data, a, b, original = span_origins.undo(ch, body.receipt, session)
    doc = writing_modes.patched_doc(ch, writing_modes.Span(start=a, end=b), original, text)
    patch = ChapterPatch(text=text, doc=doc, chapter_id=body.chapter_id, expected_revision=body.revision)
    return _save_chapter(project_id, n, patch, session, restored=data)


@router.post(WRITING + "/plan", dependencies=[Depends(private)])
def director_plan(project_id: str, n: int, body: draft_plan.Request, session: Session = Depends(get_session)):
    return draft_plan.execute(session, project_id, n, body)


@router.post(WRITING + "/enter", dependencies=[Depends(private)])
def enter_mode(project_id: str, n: int, body: writing_modes.Transition, session: Session = Depends(get_session)):
    _, agent = writing_modes.authorize(session, project_id, n, body)
    return {"mode": body.mode, "agent": agent.name if agent else None}


@router.post(WRITING + "/start", dependencies=[Depends(private)])
def start_writing(project_id: str, n: int, body: writing_modes.Command, session: Session = Depends(get_session)):
    return writing_modes.start(session, project_id, n, body)


@router.post(WRITING + "/status", dependencies=[Depends(private)])
def writing_status(project_id: str, n: int, body: writing_modes.Ticket, session: Session = Depends(get_session)):
    # Tickets identify immutable proposals. Apply the full permission, revision
    # and Director/dialogue checks without returning text on a background poll.
    result = writing_modes.result(session, project_id, n, body)
    return {"current": result["status"] == "done"}


@router.post(WRITING + "/result", dependencies=[Depends(private)])
def writing_result(project_id: str, n: int, body: writing_modes.Ticket, session: Session = Depends(get_session)):
    return writing_modes.result(session, project_id, n, body)


@router.post(WRITING + "/discard", dependencies=[Depends(private)])
def discard_writing(project_id: str, n: int, body: writing_modes.Ticket):
    writing_modes.discard(project_id, n, body)
    return {"discarded": True}


@router.post(WRITING + "/accept", response_model=ChapterOut, dependencies=[Depends(private)])
def accept_writing(project_id: str, n: int, body: writing_modes.Acceptance, session: Session = Depends(get_session)):
    entry, ch, updated, doc = writing_modes.accept(session, project_id, n, body)
    patch = ChapterPatch(text=updated, doc=doc,
                         expected_revision=entry.command.revision, chapter_id=ch.id,
                         operation_id=entry.run_id)
    return _save_chapter(project_id, n, patch, session, entry)


@router.patch(P + "/chapters/{n}", response_model=ChapterOut)
def update_chapter(project_id: str, n: int, body: ChapterPatch, session: Session = Depends(get_session)):
    return _save_chapter(project_id, n, body, session)


def _save_chapter(project_id: str, n: int, body: ChapterPatch, session: Session,
                  proposal: writing_modes.Preview | None = None, restored: dict | None = None):
    c = _chapter(session, project_id, n)
    if not guard(session, c, body, "patch"):
        return _row(c, _agent_names(session, project_id), full=True)
    data = body.model_dump(exclude_unset=True, exclude={*WriteGuard.model_fields, "preserve_previous", "edits"})
    if any(v is None for k, v in data.items() if k != "assigned_agent_id"):
        raise HTTPException(422, "Chapter fields cannot be null.")
    if "text" in data and data["text"] != c.text:
        retention.preserve_scenes(session, c, data["text"])
        data.setdefault("doc", {})
    if proposal:
        before = svc.snapshot(session, c, note="Before " + proposal.command.mode)
        target = proposal.command.target
        kind = "ai-assisted" if proposal.command.mode in ("revision", "collaborative") else "ai-generated"
        source = "director" if proposal.director_key else (
            f"proposal:{before.id}:{target.start}:{target.end}:{span_origins.digest(proposal.text)}")
        c.origins = span_origins.replace(c, target.start, target.end, proposal.text, kind, source)
    elif restored is not None:
        svc.snapshot(session, c, note="Before undoing accepted prose")
        c.origins = restored
    elif body.preserve_previous:
        svc.snapshot(session, c, note="Before resolving conflict")
    if "text" in data and not proposal and restored is None and (body.edits or data["text"] != c.text):
        c.origins = (span_origins.changed(c, data["text"], "unknown", "recovery") if body.preserve_previous
                     else span_origins.transactions(c, data["text"], body.edits or []))
    previous = c.text
    was_final = c.status == "final"
    for k, v in data.items():
        if k == "assigned_agent_id" and v == "":
            v = None
        setattr(c, k, v)
    if proposal:
        version = svc.snapshot(session, c, kind="revision", note="Accepted " + proposal.command.mode,
                               produced_by="agent:" + proposal.agent)
        version.model = proposal.model
    if "text" in data:
        story_evidence.scan(session, c)
        c.word_count = svc.word_count(c.text)
        if c.status == "planned" and c.word_count > 0:
            c.status = "drafting"
    c.updated_at = now()
    session.add(c)
    if "text" in data or "doc" in data:
        stamp = now().replace(tzinfo=None)
        auto = svc.maybe_auto_snapshot(session, c, previous) if c.text != previous else None
        if auto or c.recovery_at is None:
            c.recovery_at = stamp
        elif stamp - c.recovery_at >= timedelta(minutes=5):
            svc.snapshot(session, c, note="Timed recovery", automatic=True)
            c.recovery_at = stamp
    _touch(session, project_id)
    session.flush()
    session.refresh(c)
    result = _row(c, _agent_names(session, project_id), full=True)
    became_final = c.status == "final" and not was_final
    session.commit()
    events.publish(project_id, "chapter.updated", {"number": n, "id": result.id})
    if became_final and not access.policy(session, project_id):
        reflect.schedule(project_id, n)
    return result


@router.delete(P + "/chapters/{n}", status_code=204)
def delete_chapter(project_id: str, n: int, body: WriteGuard | None = None, session: Session = Depends(get_session)):
    c = _chapter(session, project_id, n)
    guard(session, c, body, "delete")
    retention.archive_chapter(session, c)
    _discard_suggestions(session, c)
    session.exec(sa_delete(ChapterVersion).where(col(ChapterVersion.chapter_id) == c.id))
    session.delete(c)
    session.flush()
    _renumber(session, _chapters(session, project_id))
    _touch(session, project_id)
    session.commit()
    events.publish(project_id, "chapter.updated", {"deleted": n})


@router.post(P + "/chapters/reorder", response_model=list[ChapterRow])
def reorder_chapters(project_id: str, body: ReorderIn, session: Session = Depends(get_session)):
    get_project(session, project_id)
    current = {c.id: c for c in _chapters(session, project_id)}
    if set(body.order) != set(current) or len(body.order) != len(current):
        raise HTTPException(422, "order must list every chapter id exactly once")
    _renumber(session, [current[i] for i in body.order])
    _touch(session, project_id)
    session.commit()
    events.publish(project_id, "chapter.updated", {"reordered": True})
    return list_chapters(project_id, session)


# ===================================================================== versions

class VersionOut(BaseModel):
    id: str
    chapter_id: str
    kind: str
    text: str
    word_count: int
    produced_by: str
    model: str
    note: str
    created_at: str
    # For a candidate (best-of-N alternate): the id of the draft it lost to. Parsed from the note.
    draft_id: str | None = None


class SnapshotIn(WriteGuard):
    note: str = ""
    kind: str = "snapshot"


# Older candidates carry the link only in their note: "... alternate 2 of draft <id>".
_DRAFT_REF = re.compile(r"of draft (\w+)\s*$")


def _vout(v: ChapterVersion) -> VersionOut:
    draft_id = v.draft_id
    if v.kind == "candidate" and not draft_id:
        m = _DRAFT_REF.search(v.note or "")
        draft_id = m.group(1) if m else None
    return VersionOut(**v.model_dump(exclude={"created_at", "draft_id"}), created_at=v.created_at.isoformat(),
                      draft_id=draft_id)


@router.get(P + "/chapters/{n}/versions", response_model=list[VersionOut])
def list_versions(project_id: str, n: int, session: Session = Depends(get_session)):
    c = _chapter(session, project_id, n)
    rows = session.exec(select(ChapterVersion).where(ChapterVersion.chapter_id == c.id)
                        .order_by(col(ChapterVersion.created_at).desc())).all()
    return [_vout(v) for v in rows]


@router.post(P + "/chapters/{n}/versions", response_model=VersionOut, status_code=201)
def create_version(project_id: str, n: int, body: SnapshotIn, session: Session = Depends(get_session)):
    c = _chapter(session, project_id, n)
    guard(session, c, body, "snapshot", snapshot=True)
    key = receipt(body.operation_id, c.id, body.model_dump())[:32] if body.operation_id else None
    if key and (existing := session.get(ChapterVersion, key)):
        return _vout(existing)
    v = svc.snapshot(session, c, kind=body.kind or "snapshot", note=body.note)
    if key:
        v.id = key
    session.commit()
    session.refresh(v)
    events.publish(project_id, "chapter.updated", {"number": c.number, "version": v.id})
    return _vout(v)


@router.post(P + "/versions/{version_id}/restore", response_model=ChapterOut)
def restore_version(project_id: str, version_id: str, body: WriteGuard | None = None, session: Session = Depends(get_session)):
    v = session.get(ChapterVersion, version_id)
    c = session.get(Chapter, v.chapter_id) if v else None
    if not v or not c or c.project_id != project_id:
        raise HTTPException(404, "Version not found")
    if not guard(session, c, body, f"restore:{version_id}"):
        return _row(c, _agent_names(session, project_id), full=True)
    if c.text != v.text or c.doc != v.doc:
        svc.snapshot(session, c, kind="snapshot", note="Before restore")
    c.origins = v.origins
    c.text = v.text
    c.word_count = svc.word_count(v.text)
    c.doc = v.doc or {}
    c.updated_at = now()
    session.add(c)
    _touch(session, project_id)
    session.commit()
    session.refresh(c)
    events.publish(project_id, "chapter.updated", {"number": c.number, "id": c.id, "restored": version_id})
    return _row(c, _agent_names(session, project_id), full=True)


@router.post(P + "/versions/{version_id}/use", response_model=ChapterOut)
def use_alternate(project_id: str, version_id: str, body: WriteGuard | None = None, session: Session = Depends(get_session)):
    """Make a best-of-N alternate the current text. Recorded as a new draft version, not a restore."""
    v = session.get(ChapterVersion, version_id)
    c = session.get(Chapter, v.chapter_id) if v else None
    if not v or not c or c.project_id != project_id:
        raise HTTPException(404, "Version not found")
    if v.kind != "candidate":
        raise HTTPException(400, "Only alternates can be chosen")
    if not guard(session, c, body, f"alternate:{version_id}"):
        return _row(c, _agent_names(session, project_id), full=True)
    if c.text != v.text or c.doc != v.doc:
        svc.snapshot(session, c, kind="snapshot", note="Before choosing an alternate")
    c.origins = v.origins or span_origins.single(v.text, "ai-generated", "alternate")
    session.add(ChapterVersion(chapter_id=c.id, origins=c.origins, kind="draft", text=v.text, doc=v.doc, word_count=svc.word_count(v.text),
                               produced_by="author", note="chosen from alternates"))
    c.text = v.text
    c.word_count = svc.word_count(v.text)
    c.doc = v.doc or {}
    c.updated_at = now()
    session.add(c)
    _touch(session, project_id)
    session.commit()
    session.refresh(c)
    events.publish(project_id, "chapter.updated", {"number": c.number, "id": c.id, "chosen": version_id})
    return _row(c, _agent_names(session, project_id), full=True)


# ===================================================================== codex

class CodexIn(BaseModel):
    kind: str
    name: str
    aliases: list = []
    role: str = ""
    summary: str = ""
    facts: dict = {}
    notes: str = ""
    first_chapter: int | None = None
    last_chapter: int | None = None


class CodexPatch(BaseModel):
    kind: str | None = None
    name: str | None = None
    aliases: list | None = None
    role: str | None = None
    summary: str | None = None
    facts: dict | None = None
    notes: str | None = None
    image_media_id: str | None = None
    first_chapter: int | None = None
    last_chapter: int | None = None


class CodexOut(CodexIn):
    id: str
    image_media_id: str | None
    updated_at: str


def _cout(e: CodexEntry) -> CodexOut:
    return CodexOut(**e.model_dump(exclude={"created_at", "updated_at", "project_id"}),
                    updated_at=e.updated_at.isoformat())


def _entry(session: Session, project_id: str, entry_id: str) -> CodexEntry:
    e = session.get(CodexEntry, entry_id)
    if not e or e.project_id != project_id:
        raise HTTPException(404, "Codex entry not found")
    return e


@router.get(P + "/codex", response_model=list[CodexOut])
def list_codex(project_id: str, kind: str | None = None, q: str | None = None,
               session: Session = Depends(get_session)):
    get_project(session, project_id)
    stmt = select(CodexEntry).where(CodexEntry.project_id == project_id)
    if kind:
        stmt = stmt.where(CodexEntry.kind == kind)
    rows = session.exec(stmt.order_by(CodexEntry.kind, CodexEntry.name)).all()
    if q:
        needle = q.strip().lower()
        rows = [e for e in rows if needle in e.name.lower()
                or any(needle in str(a).lower() for a in (e.aliases or []))]
    return [_cout(e) for e in rows]


@router.post(P + "/codex", response_model=CodexOut, status_code=201)
def create_codex(project_id: str, body: CodexIn, session: Session = Depends(get_session)):
    get_project(session, project_id)
    e = CodexEntry(project_id=project_id, **body.model_dump())
    session.add(e)
    _touch(session, project_id)
    session.commit()
    session.refresh(e)
    events.publish(project_id, "codex.updated", {"id": e.id})
    return _cout(e)


@router.get(P + "/codex/{entry_id}", response_model=CodexOut)
def read_codex(project_id: str, entry_id: str, session: Session = Depends(get_session)):
    return _cout(_entry(session, project_id, entry_id))


@router.patch(P + "/codex/{entry_id}", response_model=CodexOut)
def update_codex(project_id: str, entry_id: str, body: CodexPatch, session: Session = Depends(get_session)):
    e = _entry(session, project_id, entry_id)
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(e, k, v)
    e.updated_at = now()
    session.add(e)
    session.commit()
    session.refresh(e)
    events.publish(project_id, "codex.updated", {"id": e.id})
    return _cout(e)


@router.delete(P + "/codex/{entry_id}", status_code=204)
def delete_codex(project_id: str, entry_id: str, session: Session = Depends(get_session)):
    e = _entry(session, project_id, entry_id)
    session.exec(sa_delete(CodexLink).where(
        or_(CodexLink.source_id == entry_id, CodexLink.target_id == entry_id)))
    session.delete(e)
    session.commit()
    events.publish(project_id, "codex.updated", {"id": entry_id, "deleted": True})


# ---- links

class LinkIn(BaseModel):
    source_id: str
    target_id: str
    label: str = ""
    since_chapter: int | None = None


class LinkOut(LinkIn):
    id: str


@router.get(P + "/codex-links", response_model=list[LinkOut])
def list_links(project_id: str, entry: str | None = None, session: Session = Depends(get_session)):
    stmt = select(CodexLink).where(CodexLink.project_id == project_id)
    if entry:
        stmt = stmt.where(or_(CodexLink.source_id == entry, CodexLink.target_id == entry))
    return [LinkOut(**link.model_dump(exclude={"project_id"})) for link in session.exec(stmt).all()]


@router.post(P + "/codex-links", response_model=LinkOut, status_code=201)
def create_link(project_id: str, body: LinkIn, session: Session = Depends(get_session)):
    _entry(session, project_id, body.source_id)
    _entry(session, project_id, body.target_id)
    link = CodexLink(project_id=project_id, **body.model_dump())
    session.add(link)
    session.commit()
    session.refresh(link)
    events.publish(project_id, "codex.updated", {"link": link.id})
    return LinkOut(**link.model_dump(exclude={"project_id"}))


@router.delete(P + "/codex-links/{link_id}", status_code=204)
def delete_link(project_id: str, link_id: str, session: Session = Depends(get_session)):
    link = session.get(CodexLink, link_id)
    if not link or link.project_id != project_id:
        raise HTTPException(404, "Link not found")
    session.delete(link)
    session.commit()
    events.publish(project_id, "codex.updated", {"link": link_id, "deleted": True})


# ---- plot threads

class ThreadIn(BaseModel):
    name: str
    kind: str = "subplot"
    status: str = "open"
    priority: int = 2
    planted_chapter: int | None = None
    target_chapter: int | None = None
    last_advanced_chapter: int | None = None
    notes: str = ""


class ThreadPatch(BaseModel):
    name: str | None = None
    kind: str | None = None
    status: str | None = None
    priority: int | None = None
    planted_chapter: int | None = None
    target_chapter: int | None = None
    last_advanced_chapter: int | None = None
    notes: str | None = None


class ThreadOut(ThreadIn):
    id: str


def _thread(session: Session, project_id: str, thread_id: str) -> PlotThread:
    t = session.get(PlotThread, thread_id)
    if not t or t.project_id != project_id:
        raise HTTPException(404, "Plot thread not found")
    return t


@router.get(P + "/plot-threads", response_model=list[ThreadOut])
def list_threads(project_id: str, session: Session = Depends(get_session)):
    rows = session.exec(select(PlotThread).where(PlotThread.project_id == project_id)
                        .order_by(col(PlotThread.priority), col(PlotThread.name))).all()
    return [ThreadOut(**t.model_dump(exclude={"project_id"})) for t in rows]


@router.post(P + "/plot-threads", response_model=ThreadOut, status_code=201)
def create_thread(project_id: str, body: ThreadIn, session: Session = Depends(get_session)):
    get_project(session, project_id)
    t = PlotThread(project_id=project_id, **body.model_dump())
    session.add(t)
    session.commit()
    session.refresh(t)
    events.publish(project_id, "codex.updated", {"thread": t.id})
    return ThreadOut(**t.model_dump(exclude={"project_id"}))


@router.patch(P + "/plot-threads/{thread_id}", response_model=ThreadOut)
def update_thread(project_id: str, thread_id: str, body: ThreadPatch, session: Session = Depends(get_session)):
    t = _thread(session, project_id, thread_id)
    for k, v in body.model_dump(exclude_unset=True).items():
        setattr(t, k, v)
    session.add(t)
    session.commit()
    session.refresh(t)
    events.publish(project_id, "codex.updated", {"thread": t.id})
    return ThreadOut(**t.model_dump(exclude={"project_id"}))


@router.delete(P + "/plot-threads/{thread_id}", status_code=204)
def delete_thread(project_id: str, thread_id: str, session: Session = Depends(get_session)):
    session.delete(_thread(session, project_id, thread_id))
    session.commit()
    events.publish(project_id, "codex.updated", {"thread": thread_id, "deleted": True})


# ===================================================================== continuity

class ExemptionIn(BaseModel):
    key: str
    reason: str = ""
    review_token: str | None = None
    as_of: int | None = None
    message: str = ""  # the finding's text, so the decision memory reads well


class ExemptionOut(BaseModel):
    id: str
    finding_key: str
    reason: str
    created_at: str


def _review_token(pid: str, revision: int | None, chapter: int | None, finding: dict) -> str:
    return receipt("review", pid, {"policy_revision": revision, "chapter": chapter, "finding": finding})


@router.get(P + "/continuity")
def get_continuity(project_id: str, chapter: int | None = Query(None), session: Session = Depends(get_session)):
    get_project(session, project_id)
    findings = continuity_findings(session, project_id, chapter)
    counts = {s: sum(1 for f in findings if f["severity"] == s) for s in ("critical", "warning", "info")}
    policy = access.policy(session, project_id)
    for f in findings:
        token = _review_token(project_id, policy.revision if policy else None, chapter, f)
        f.update(review_token=token, as_of=chapter)
    return {"findings": findings, "counts": counts, "coverage": {"deterministic": "complete", "model": "not_run"}}


@router.get(P + "/continuity/exemptions", response_model=list[ExemptionOut])
def list_exemptions(project_id: str, session: Session = Depends(get_session)):
    rows = session.exec(select(ContinuityExemption).where(ContinuityExemption.project_id == project_id)
                        .order_by(col(ContinuityExemption.created_at).desc())).all()
    return [ExemptionOut(id=x.id, finding_key=x.finding_key, reason=x.reason, created_at=x.created_at.isoformat())
            for x in rows]


@router.post(P + "/continuity/exemptions", response_model=ExemptionOut, status_code=201)
def create_exemption(project_id: str, body: ExemptionIn, session: Session = Depends(get_session)):
    get_project(session, project_id)
    # Serialize repeat approvals even when two tabs submit the same finding.
    session.exec(select(Project).where(Project.id == project_id).with_for_update()).one()
    policy = access.policy(session, project_id)
    if policy:
        access.lock(session, policy, policy.revision)
    existing = session.exec(select(ContinuityExemption).where(
        ContinuityExemption.project_id == project_id, ContinuityExemption.finding_key == body.key)).first()
    if existing:
        x = existing
    else:
        if policy or body.review_token:
            current = next((f for f in continuity_findings(session, project_id, body.as_of)
                            if f["key"] == body.key), None)
            if not current or body.review_token != _review_token(
                project_id, policy.revision if policy else None, body.as_of, current
            ):
                raise HTTPException(409, "Review the current finding before marking it intentional.")
            body.message = current["message"]
        x = ContinuityExemption(project_id=project_id, finding_key=body.key, reason=body.reason)
        if policy:
            access.record(session, policy, "review.intentional", policy.owner, ["exemption:" + x.id])
        session.add(x)
        what = body.message or body.key
        content = f"The author ruled this intentional, not a continuity error: {what}"
        if body.reason:
            content += f" Reason: {body.reason}"
        session.add(Memory(project_id=project_id, agent_id=None, kind="decision", content=content,
                           source="exemption:" + x.id, importance=0.8))
        session.commit()
        session.refresh(x)
        events.publish(project_id, "memory.created", {"kind": "decision"})
        events.publish(project_id, "codex.updated", {"exemption": body.key})
    return ExemptionOut(id=x.id, finding_key=x.finding_key, reason=x.reason, created_at=x.created_at.isoformat())


@router.delete(P + "/continuity/exemptions/{key:path}", status_code=204)
def delete_exemption(project_id: str, key: str, session: Session = Depends(get_session)):
    rows = session.exec(select(ContinuityExemption).where(
        ContinuityExemption.project_id == project_id, ContinuityExemption.finding_key == key)).all()
    if not rows:
        raise HTTPException(404, "Exemption not found")
    policy = access.policy(session, project_id)
    if policy:
        access.lock(session, policy, policy.revision, advance=True)
        access.record(session, policy, "review.revoke", policy.owner, ["exemption:" + x.id for x in rows])
    for x in rows:
        for m in session.exec(select(Memory).where(
            Memory.project_id == project_id, Memory.kind == "decision", Memory.source == "exemption:" + x.id
        )).all():
            session.delete(m)
        session.delete(x)
    session.commit()
    events.publish(project_id, "memory.deleted", {"kind": "decision"})
    events.publish(project_id, "codex.updated", {"exemption": key, "deleted": True})


# ===================================================================== sample book

@router.post("/projects/sample", response_model=ProjectOut, status_code=201)
def create_sample(session: Session = Depends(get_session)):
    p = svc.create_sample_book(session)
    session.commit()
    session.refresh(p)
    return project_out(session, p)


def _contains_pattern(text: str) -> str:
    """LIKE pattern matching `text` literally (user's % and _ are escaped; escape char is backslash)."""
    escaped = text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


# Light search used by the command palette: chapters and Codex entries across books.
@router.get("/search")
def search(q: str = "", session: Session = Depends(get_session)):
    needle = _contains_pattern(q.strip())
    chapters = session.exec(select(Chapter.project_id, Chapter.number, Chapter.title)
                            .where(col(Chapter.title).ilike(needle, escape="\\")).limit(20)).all() if q else []
    entries = session.exec(select(CodexEntry.project_id, CodexEntry.id, CodexEntry.name, CodexEntry.kind)
                           .where(col(CodexEntry.name).ilike(needle, escape="\\")).limit(20)).all() if q else []
    return {
        "chapters": [{"project_id": a, "number": b, "title": c} for a, b, c in chapters],
        "codex": [{"project_id": a, "id": b, "name": c, "kind": d} for a, b, c, d in entries],
    }
