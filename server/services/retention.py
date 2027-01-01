"""Local recycle bin. Portable backups cannot restore permissions or bin metadata."""

import hashlib
import json
import re
import secrets
import shutil
from datetime import datetime, timedelta
from pathlib import Path

import sqlalchemy as sa
from fastapi import HTTPException
from fastapi.encoders import jsonable_encoder
from pydantic import BaseModel, ConfigDict, Field
from sqlmodel import Session, SQLModel, col, select

from ..config import settings
from ..models import (
    Agent,
    AudioTrack,
    BetaRound,
    Chapter,
    ChapterVersion,
    CodexEntry,
    CoverDesign,
    DirectorPlan,
    DispatchAttempt,
    DispatchConfig,
    LanguageProfile,
    Media,
    Project,
    RetentionRecord,
    Thread,
    Translation,
    VersionDecision,
)
from ..models.base import now
from ..publish.media import file_path
from . import access, span_origins
from .book import word_count

ITEMS = ("project", "chapter", "scene", "media")
BREAK = re.compile(r"(?m)^[ \t]*(?:\*[ \t]*\*[ \t]*\*|---+)[ \t]*\r?$")


class Policy(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    project: int = Field(default=90, ge=1, le=3650)
    chapter: int = Field(default=90, ge=1, le=3650)
    scene: int = Field(default=90, ge=1, le=3650)
    media: int = Field(default=90, ge=1, le=3650)
    snapshots: int = Field(default=30, ge=1, le=3650)
    logs: int = Field(default=30, ge=1, le=3650)


def record(s: Session, pid: str, kind: str, payload: dict) -> RetentionRecord:
    row = RetentionRecord(project_id=pid, kind=kind, created_at=now(), payload=payload)
    s.add(row)
    return row


def policy(s: Session) -> Policy:
    row = s.get(RetentionRecord, "policy")
    return Policy(**row.payload) if row else Policy()


def records(s: Session, pid: str, kind: str):
    return s.exec(select(RetentionRecord).where(RetentionRecord.project_id == pid,
                                               RetentionRecord.kind == kind)).all()


def withdrawn(s: Session, pid: str) -> bool:
    return bool(access.policy(s, pid) or records(s, pid, "withdrawn"))


def withdraw(s: Session, pid: str) -> None:
    if not records(s, pid, "withdrawn"):
        record(s, pid, "withdrawn", {})


def scenes(chapter: dict) -> list[dict]:
    parts = BREAK.split(chapter["text"])
    groups: list[list] = [[]]
    nodes = (chapter.get("doc") or {}).get("content")
    for node in nodes if isinstance(nodes, list) else []:
        if isinstance(node, dict) and node.get("type") == "horizontalRule":
            groups.append([])
        else:
            groups[-1].append(node)
    rows = span_origins.spans(chapter["text"], chapter.get("origins", {}))
    result = []
    cursor = 0
    for i, part in enumerate(parts):
        text = part.strip()
        if not text:
            continue
        start = chapter["text"].index(text, cursor)
        cursor = start + len(text)
        doc = {"type": "doc", "content": groups[i]} if len(groups) == len(parts) and groups[i] else {}
        result.append({"text": text, "doc": doc, "origins": {"spans": span_origins.cut(rows, start, cursor)}})
    return result


def preserve_scenes(s: Session, c: Chapter, new_text: str) -> None:
    """Keep the pre-edit scene boundaries when an edit removes a break or clears prose."""
    if c.text.strip() and (not new_text.strip() or len(BREAK.findall(new_text)) < len(BREAK.findall(c.text))):
        record(s, c.project_id, "scene", {"title": c.title, "chapter_id": c.id,
                                          "scenes": scenes(c.model_dump())})


def archive_chapter(s: Session, c: Chapter) -> None:
    plan = s.get(DirectorPlan, c.id)
    versions = s.exec(select(ChapterVersion).where(ChapterVersion.chapter_id == c.id)).all()
    decisions = s.exec(select(VersionDecision).where(col(VersionDecision.version_id).in_(
        [v.id for v in versions]))).all()
    threads = s.exec(select(Thread).where(Thread.project_id == c.project_id, Thread.chapter == c.number)).all()
    tracks = s.exec(select(AudioTrack).where(AudioTrack.project_id == c.project_id, AudioTrack.chapter == c.number)).all()
    record(s, c.project_id, "chapter", {
        "title": c.title, "chapter": c.model_dump(mode="json"),
        "director": plan.model_dump(mode="json") if plan else None,
        "versions": [v.model_dump(mode="json") for v in versions],
        "decisions": [v.model_dump(mode="json") for v in decisions],
        "threads": [t.id for t in threads], "tracks": [t.id for t in tracks],
    })
    for thread in threads:
        thread.chapter = None
    for track in tracks:
        track.chapter = 0
    p = access.policy(s, c.project_id)
    if p:
        p.rules = {k: v for k, v in p.rules.items() if k != "chapter:" + c.id}
        p.revision += 1
    # Never let a shared chapter number silently reveal the next chapter.
    close_rounds(s, c.project_id, {c.number})
    s.flush()


def close_rounds(s: Session, pid: str, affected: set[int]) -> None:
    for r in s.exec(select(BetaRound).where(BetaRound.project_id == pid, BetaRound.status == "open")):
        if affected.intersection(r.chapters):
            r.status = "closed"


def renumber_links(s: Session, ordered: list[Chapter]) -> None:
    changes = {c.number: i for i, c in enumerate(ordered, 1) if c.number != i}
    if not changes:
        return
    pid = ordered[0].project_id
    close_rounds(s, pid, set(changes))
    links: list[Thread | AudioTrack | VersionDecision] = [
        *s.exec(select(Thread).where(Thread.project_id == pid, col(Thread.chapter).in_(changes.keys()))),
        *s.exec(select(AudioTrack).where(AudioTrack.project_id == pid, col(AudioTrack.chapter).in_(changes.keys()))),
        *s.exec(select(VersionDecision).where(VersionDecision.project_id == pid, col(VersionDecision.chapter).in_(changes.keys()))),
    ]
    for row in links:
        if row.chapter is not None:
            row.chapter = changes[row.chapter]


def archive_media(s: Session, m: Media) -> None:
    if (s.exec(select(CoverDesign.id).where(CoverDesign.front_media_id == m.id)).first()
            or s.exec(select(CodexEntry.id).where(CodexEntry.image_media_id == m.id)).first()):
        raise HTTPException(409, "Still used by a cover or Codex entry. Remove those references first.")
    record(s, m.project_id, "media", {"title": m.filename, "media": m.model_dump(mode="json")})
    s.delete(m)
    s.commit()


def _project_rows(s: Session, pid: str) -> dict:
    """Follow ownership, never secondary references or instance settings."""
    parents = {"betareader": "round_id", "betacomment": "round_id", "betaprogress": "reader_id",
               "directorplan": "chapter_id", "chapterversion": "chapter_id", "message": "thread_id", "researchsource": "task_id"}
    rows: dict = {}
    for table in SQLModel.metadata.sorted_tables:
        name = table.name
        if name in ("retentionrecord", "continuityscan", "continuitycodexsnapshot"):
            continue
        if name == "project":
            condition = table.c.id == pid
        elif "project_id" in table.c:
            condition = table.c.project_id == pid
        elif name in parents:
            fk = table.c[parents[name]]
            parent = next(iter(fk.foreign_keys)).column.table.name
            condition = fk.in_([row["id"] for row in rows[parent]])
        else:
            continue
        data = s.execute(sa.select(table).where(condition).with_for_update()).mappings()
        rows[name] = [jsonable_encoder(dict(r)) for r in data]
    return rows


def _directory(key: str, vault: bool = False) -> Path:
    cfg = settings()
    root = cfg.data_dir / "recycle" if vault else cfg.media_dir
    target = root / key
    if (not re.fullmatch(r"[A-Za-z0-9_-]+", key) or root.resolve() != root or target.resolve() != target
            or (target.exists() and not target.is_dir())):
        raise HTTPException(409, "Unsafe recovery path.")
    return target


def _commit_move(s: Session, src: Path, dest: Path, needed: bool) -> None:
    s.flush()
    if dest.exists() or src.exists() != needed:
        raise HTTPException(409, "Project files changed. Check storage before continuing.")
    if needed:
        dest.parent.mkdir(parents=True, exist_ok=True)
        src.rename(dest)
    try:
        s.commit()
    except Exception:
        if needed:
            dest.rename(src)
        raise


def archive_project(s: Session, project: Project) -> None:
    pid = project.id
    rows = _project_rows(s, pid)
    if not rows["project"] or any(r["status"] in ("queued", "running") for r in rows["run"]):
        raise HTTPException(409, "Finish or cancel active work before recycling this book.")
    if rows["projectaccess"]:
        withdraw(s, pid)
    config = s.get(DispatchConfig, pid)
    if config:
        s.delete(config)
    src = _directory(pid)
    item = record(s, pid, "project", {"title": project.title, "rows": rows, "files": src.exists()})
    s.delete(project)
    _commit_move(s, src, _directory(item.id, True), src.exists())


def _reset_plan(data: dict) -> dict:
    # Restored history is readable, but old reservations and approvals are not reusable.
    state = data["state"]
    return {**data, "serial": data["serial"] + 1,
            "state": {**state, "pending": "", "base": -1, "through": state["done"], "allowed": ""}}


def _restore_project(s: Session, item: RetentionRecord) -> None:
    pid = item.project_id
    rows = item.payload["rows"]
    if s.get(Project, pid):
        raise HTTPException(409, "The project already exists.")
    for table in SQLModel.metadata.sorted_tables:
        for original in rows.get(table.name, []):
            data = dict(original)
            for column in table.columns:
                if isinstance(column.type, sa.DateTime) and isinstance(data.get(column.name), str):
                    data[column.name] = datetime.fromisoformat(data[column.name])
            if table.name == "projectaccess":
                data.update(rules={}, scenes={}, revision=data["revision"] + 1)
            elif table.name == "betareader":
                data["token"] = secrets.token_urlsafe(24)
            elif table.name == "betaround":
                data["status"] = "closed"
            elif table.name == "agent":
                data.update(autonomy="ask", grants={})
            elif table.name == "directorplan":
                data = _reset_plan(data)
            elif table.name == "chapter":
                data.update(revision=data["revision"] + 1, last_write=None)
            s.execute(table.insert().values(**data))
    _commit_move(s, _directory(item.id, True), _directory(pid), item.payload["files"])


def item_scenes(item: RetentionRecord) -> list[dict]:
    return scenes(item.payload["chapter"]) if item.kind == "chapter" else item.payload.get("scenes", [])


def restore(s: Session, item: RetentionRecord, scene: int | None) -> dict:
    pid, payload = item.project_id, item.payload
    if expired(item, policy(s)):
        raise HTTPException(410, "The retention period has expired.")
    result: dict = {"project_id": pid}
    if scene is None:
        if item.kind == "scene":
            raise HTTPException(422, "Select a scene.")
        s.delete(item)
        s.flush()
        if item.kind == "project":
            _restore_project(s, item)
            return result
    p = s.get(Project, pid)
    if not p:
        raise HTTPException(409, "Restore the book first.")
    if scene is not None:
        parts = item_scenes(item)
        if not 0 <= scene < len(parts):
            raise HTTPException(422, "Scene unavailable.")
        part = parts[scene]
        c = Chapter(project_id=pid, title=f"Recovered scene {scene + 1}", number=1,
                    word_count=word_count(part["text"]), **part)
    elif item.kind == "media":
        m = Media.model_validate(payload["media"])
        if not file_path(m).is_file():
            raise HTTPException(409, "The media file is unavailable.")
        existing = s.exec(select(Media).where(Media.project_id == pid, Media.sha256 == m.sha256)).first()
        if not existing:
            s.add(m)
        s.commit()
        return result
    else:
        c = Chapter.model_validate(payload["chapter"])
        if s.get(Chapter, c.id):
            raise HTTPException(409, "The chapter already exists.")
        if c.assigned_agent_id and not s.exec(select(Agent).where(Agent.project_id == pid,
                                                                 Agent.id == c.assigned_agent_id)).first():
            c.assigned_agent_id = None
        c.last_write = None
        c.revision += 1
    c.number = (s.exec(select(sa.func.max(Chapter.number)).where(Chapter.project_id == pid)).one() or 0) + 1
    p.updated_at = c.updated_at = now()
    s.add(c)
    s.flush()
    if scene is None:
        if payload.get("director"):
            s.add(DirectorPlan.model_validate(_reset_plan(payload["director"])))
        s.add_all(ChapterVersion.model_validate(v) for v in payload["versions"])
        s.flush()
        for decision in payload["decisions"]:
            s.add(VersionDecision.model_validate({**decision, "chapter": c.number}))
        for tid in payload["threads"]:
            thread = s.get(Thread, tid)
            if thread and thread.project_id == pid and thread.chapter is None:
                thread.chapter = c.number
        for aid in payload["tracks"]:
            track = s.get(AudioTrack, aid)
            if track and track.project_id == pid and track.chapter == 0:
                track.chapter = c.number
    result.update(chapter_id=c.id, number=c.number)
    s.commit()
    return result


def expired(item: RetentionRecord, config: Policy) -> bool:
    return item.created_at.replace(tzinfo=None) + timedelta(days=getattr(config, item.kind)) <= now().replace(tzinfo=None)


def summary(s: Session, item: RetentionRecord, config: Policy) -> dict:
    pid = item.project_id
    data = item.payload
    deadline = item.created_at + timedelta(days=getattr(config, item.kind))
    return {"id": item.id, "project_id": pid, "title": data.get("title") or "Untitled",
            "kind": item.kind, "expires": deadline.date(), "expired": expired(item, config),
            "available": item.kind == "project" or s.get(Project, pid) is not None,
            "versions": len(data.get("versions", [])), "scenes": len(item_scenes(item))}


def _shared(s: Session, item: RetentionRecord) -> int:
    sha = item.payload["media"]["sha256"]
    pid = item.project_id
    active = s.exec(select(Media.id).where(Media.project_id == pid, Media.sha256 == sha)).all()
    return len(active) + sum(other.id != item.id and other.payload["media"]["sha256"] == sha
                             for other in records(s, pid, "media"))


def token(data: dict) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, default=str).encode()).hexdigest()


def preview(s: Session, item: RetentionRecord) -> dict:
    info = summary(s, item, policy(s))
    pid = item.project_id
    project = s.get(Project, pid)
    data = item.payload
    info["book"] = project.title if project else data["title"] if item.kind == "project" else "Recycled book"
    info["exports"] = sorted(r.created_at.date() for r in records(s, pid, "export"))
    info["shared"] = _shared(s, item) if item.kind == "media" else 0
    info["dependencies"] = {name: len(values) for name, values in data.get("rows", {}).items() if values}
    info["chapter_id"] = data.get("chapter", {}).get("id", data.get("chapter_id"))
    if item.kind in ("chapter", "project"):
        info["dependencies"]["translations"] = len(s.exec(_translations(pid, item)).all())
    if item.kind == "project":
        from .source_inventory import inventory as source_rows

        info["dependencies"]["source receipts"] = len(source_rows(s, "book/" + pid))
        info["dependencies"]["other recycled items"] = len(children(s, pid))
    if item.kind == "chapter":
        info["dependencies"].update(decisions=len(data["decisions"]), conversations=len(data["threads"]),
                                    recordings=len(data["tracks"]))
    files = []
    if item.kind == "project":
        root = _directory(item.id, True)
        if root.exists() != data["files"]:
            raise HTTPException(409, "Recycled book storage changed. Check the local files.")
        files = sorted(root.rglob("*"))
    elif item.kind == "media" and project:
        files = [file_path(Media.model_validate(data["media"]))]
    inventory = [(str(path.name), stat.st_size, stat.st_mtime_ns)
                 for path in files if path.is_file() for stat in [path.lstat()]]
    if inventory:
        info["dependencies"]["files"] = len(inventory)
    info["inventory"] = token({"files": inventory})
    info["choices"] = [] if info["expired"] or not info["available"] else [
        {"index": i, "sample": part["text"][:100]} for i, part in enumerate(item_scenes(item))]
    info["confirmation"] = token(info)
    return info


def children(s: Session, pid: str):
    return s.exec(select(RetentionRecord).where(RetentionRecord.project_id == pid,
                  col(RetentionRecord.kind).in_(("chapter", "scene", "media")))).all()


def _translations(pid: str, item: RetentionRecord):
    query = select(Translation.id).where(Translation.scope == "book/" + pid)
    if item.kind == "chapter":
        query = query.where(Translation.chapter_key == item.payload["chapter"]["id"])
    return query


def purge(s: Session, item: RetentionRecord, confirmation: str) -> None:
    info = preview(s, item)
    if not info["available"] or info["confirmation"] != confirmation:
        raise HTTPException(409, "Review the current dependencies before permanent deletion.")
    pid = item.project_id
    path = None
    if item.kind == "project":
        if s.get(Project, pid):
            raise HTTPException(409, "The book has already been restored.")
        path = _directory(item.id, True)
        from .source_inventory import inventory, remove

        profile = s.get(LanguageProfile, "book/" + pid)
        if profile:
            s.delete(profile)
        remove(s, inventory(s, "book/" + pid))
        for child in children(s, pid):
            s.delete(child)
    elif item.kind == "media" and not info["shared"]:
        m = Media.model_validate(item.payload["media"])
        path = file_path(m)
        if path.resolve().parent != _directory(pid) or path.is_symlink():
            raise HTTPException(409, "Unsafe media path.")
    if item.kind in ("chapter", "project"):
        s.execute(sa.delete(Translation).where(col(Translation.id).in_(_translations(pid, item))))
    # Keep only a receipt, never prose, titles, permission grants or private filenames.
    item.payload = {"category": item.kind}
    item.kind = "purged"
    item.created_at = now()
    if not path or not path.exists():
        s.commit()
        return
    # Keep the original recoverable if committing the deletion receipt fails.
    pending = _directory("purging-" + item.id, True)
    _commit_move(s, path, pending, True)
    try:
        if item.payload["category"] == "project":
            shutil.rmtree(pending)
        else:
            pending.unlink()
    except OSError as exc:
        raise HTTPException(500, f"Record removed. Local cleanup still needed in recycle/{pending.name}.") from exc


def cleanup_candidates(s: Session) -> dict[str, list[str]]:
    from .dispatch_policy import periods

    config = policy(s)
    stamp = now()
    # Keep active holds and all charges that can still affect a spending period.
    cutoff = stamp - timedelta(days=config.logs)
    logs = s.exec(select(DispatchAttempt.id).where(DispatchAttempt.created_at <= cutoff,
                  DispatchAttempt.created_at < min(periods().values()),
                  DispatchAttempt.status != "reserved")).all()
    snaps = s.exec(select(ChapterVersion.id).where(col(ChapterVersion.automatic).is_(True),
                   ChapterVersion.created_at <= stamp - timedelta(days=config.snapshots))).all()
    return {"snapshots": sorted(snaps), "logs": sorted(logs)}
