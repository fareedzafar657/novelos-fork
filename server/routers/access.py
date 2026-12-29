"""Owner actions use the same authenticated, single-studio boundary as the editor."""

from collections.abc import Sequence
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from .. import events
from ..agents import context
from ..db import get_session
from ..models import Chapter, CodexEntry, Disclosure, Memory, Message, Project, ProjectAccess, ResearchTask, Run, Thread
from ..services import access, retention
from ..services.release_review import digest

router = APIRouter(prefix="/projects/{pid}/access", tags=["disclosure"])


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid")
    revision: int = Field(ge=1)


class Review(Change):
    stamp: str
    grant: access.Grant | None


class SetScene(Change):
    scene: access.Scene


class Preview(Change):
    agent_id: str
    chapter: int | None = Field(default=None, ge=1)
    task: Literal["plan", "draft", "edit", "chat", "check", "voice", "revise"] = "draft"
    thread_id: str | None = None
    instruction: str = ""


def _get(s: Session, pid: str) -> ProjectAccess:
    p = access.policy(s, pid)
    if not p:
        raise HTTPException(404, "Protected project unavailable.")
    return p


def _changed(s: Session, p: ProjectAccess, action: str, key: str) -> dict:
    pid, revision = p.project_id, p.revision
    access.record(s, p, action, p.owner, [key] if key else [])
    try:
        s.commit()
    except IntegrityError as e:
        s.rollback()
        raise HTTPException(409, access.REVOKED) from e
    events.publish(pid, "access.updated", {"revision": revision})
    return {"revision": revision}


@router.get("")
def settings(pid: str, response: Response, s: Session = Depends(get_session)):
    response.headers["Cache-Control"] = "no-store"
    if not s.get(Project, pid):
        raise HTTPException(404, "Project unavailable.")
    p = access.policy(s, pid)
    if not p:
        return {"protected": False}
    history = s.exec(select(Disclosure).where(Disclosure.project_id == pid)
                     .order_by(col(Disclosure.created_at).desc()).limit(100)).all()
    return {"protected": True, "owner": p.owner, "revision": p.revision, "scenes": p.scenes,
            "history": history}


@router.post("/protect")
def protect(pid: str, s: Session = Depends(get_session)):
    if not s.get(Project, pid):
        raise HTTPException(404, "Project unavailable.")
    if access.policy(s, pid):
        raise HTTPException(409, access.REVOKED)
    if s.exec(select(Run.id).where(Run.project_id == pid, col(Run.status).in_(["running", "queued"]))).first() or (
        s.exec(select(ResearchTask.id).where(ResearchTask.project_id == pid,
               col(ResearchTask.status).in_(["queued", "browsing", "synthesizing"]))).first()
    ):
        raise HTTPException(409, "Finish or cancel active work before protecting this project.")
    # Never infer consent from legacy agent_id=NULL (which may be a deleted agent).
    retention.withdraw(s, pid)
    p = ProjectAccess(project_id=pid)
    s.add(p)
    return _changed(s, p, "protect", "")


@router.get("/records/{kind}")
def records(pid: str, kind: Literal["memory", "chapter", "message", "codex"], response: Response,
            offset: int = 0, s: Session = Depends(get_session)):
    response.headers["Cache-Control"] = "no-store"
    p = _get(s, pid)
    rows: Sequence[access.Resource]
    offset = max(0, offset)
    if kind == "message":
        rows = s.exec(select(Message).join(Thread).where(Thread.project_id == pid)
                      .order_by(col(Message.id)).offset(offset).limit(101)).all()
    elif kind == "memory":
        rows = s.exec(select(Memory).where(Memory.project_id == pid)
                      .order_by(col(Memory.id)).offset(offset).limit(101)).all()
    elif kind == "chapter":
        rows = s.exec(select(Chapter).where(Chapter.project_id == pid)
                      .order_by(col(Chapter.number)).offset(offset).limit(101)).all()
    else:
        rows = s.exec(select(CodexEntry).where(CodexEntry.project_id == pid)
                      .order_by(col(CodexEntry.id)).offset(offset).limit(101)).all()
    items = []
    for row in rows:
        key = f"{kind}:{row.id}"
        rule = p.rules.get(key)
        stamp = access.stamp(row)
        label = row.content if isinstance(row, Memory) else row.title if isinstance(row, Chapter) else (
            row.name if isinstance(row, CodexEntry) else row.body)
        items.append({"id": row.id, "label": label[:160], "stamp": stamp,
                      "grant": {k: v for k, v in rule.items() if k != "stamp"} if rule and rule["stamp"] == stamp else None,
                      "changed": bool(rule and rule["stamp"] != stamp)})
    return {"items": items[:100], "more": len(items) > 100, "revision": p.revision}


@router.get("/records/{kind}/{rid}")
def review_content(pid: str, kind: str, rid: str, response: Response, s: Session = Depends(get_session)):
    response.headers["Cache-Control"] = "no-store"
    _get(s, pid)
    row = access.resource(s, pid, kind, rid)
    if isinstance(row, Chapter):
        text = f"{row.title}\n\n{row.text}"
    elif isinstance(row, CodexEntry):
        text = f"{row.name}\n{row.summary}"
    elif isinstance(row, Memory):
        text = row.content
    else:
        text = row.body
    return {"text": text, "stamp": access.stamp(row)}


@router.put("/records/{kind}/{rid}")
def review(pid: str, kind: str, rid: str, body: Review, s: Session = Depends(get_session)):
    p = _get(s, pid)
    access.lock(s, p, body.revision, advance=True)
    row = access.resource(s, pid, kind, rid)
    if body.stamp != access.stamp(row):
        raise HTTPException(409, access.REVOKED)
    key = f"{kind}:{rid}"
    rules = dict(p.rules)
    if body.grant:
        access.check_grant(s, pid, kind, body.grant)
        rules[key] = {**body.grant.model_dump(), "stamp": body.stamp}
    else:
        rules.pop(key, None)
    p.rules = rules
    return _changed(s, p, "grant" if body.grant else "revoke", key)


@router.put("/scenes/{chapter_id}")
def set_scene(pid: str, chapter_id: str, body: SetScene, s: Session = Depends(get_session)):
    p = _get(s, pid)
    access.lock(s, p, body.revision, advance=True)
    access.resource(s, pid, "chapter", chapter_id)
    p.scenes = {**p.scenes, chapter_id: body.scene.model_dump()}
    return _changed(s, p, "scene", chapter_id)


def _preview(pid: str, body: Preview, response: Response, s: Session, *, disclose: bool):
    response.headers["Cache-Control"] = "no-store"
    p = _get(s, pid)
    if p.revision != body.revision:
        raise HTTPException(409, access.REVOKED)
    agent = access.active_agent(s, pid, body.agent_id)
    pack = context.build(s, pid, agent, body.task, body.chapter, body.instruction, thread_id=body.thread_id)
    if disclose:
        access.lock(s, p, body.revision)
    elif _get(s, pid).revision != body.revision:
        raise HTTPException(409, access.REVOKED)
    access.active_agent(s, pid, body.agent_id)
    for key in pack.resources:
        kind, rid = key.split(":", 1)
        row = access.resource(s, pid, kind, rid)
        s.refresh(row)
        if p.rules[key]["stamp"] != access.stamp(row):
            raise HTTPException(409, access.REVOKED)
    snapshot = digest([pid, body.model_dump(mode="json"), pack.system, pack.user, pack.resources])
    if not disclose:
        return {"snapshot": snapshot}
    access.record(s, p, "preview." + body.task, "agent:" + body.agent_id, pack.resources)
    s.commit()
    return {"system": pack.system, "user": pack.user, "revision": body.revision,
            "resources": pack.resources, "snapshot": snapshot}


@router.post("/preview")
def preview(pid: str, body: Preview, response: Response, s: Session = Depends(get_session)):
    return _preview(pid, body, response, s, disclose=True)


@router.post("/preview/status")
def preview_status(pid: str, body: Preview, response: Response, s: Session = Depends(get_session)):
    return _preview(pid, body, response, s, disclose=False)
