"""Allowlisted story snapshots. No portable backups, reader data, credentials or running work."""

from copy import deepcopy

from fastapi import HTTPException
from sqlmodel import Session, select

from ..models import (
    BookReview,
    Chapter,
    CodexEntry,
    CodexLink,
    ContinuityExemption,
    Memory,
    PlotThread,
    Project,
    ProjectAccess,
    StoryBranch,
    StoryPolicy,
    StoryRecord,
    UniverseMembership,
    UniverseRelease,
    WorldTimeline,
)
from ..models.base import new_id
from ..models.branches import Proposal
from ..models.world_events import World
from . import chronology, impact, retention
from .release_review import digest


def pin(s: Session, pid: str):
    return s.exec(select(UniverseMembership.release_id).where(UniverseMembership.project_id == pid)).first()


def snapshot(s: Session, book: Project) -> dict:
    pid = book.id

    def rows(model, *exclude):
        query = select(model).where(model.project_id == pid).order_by(model.id)
        return [
            r.model_dump(mode="json", exclude={"project_id", "created_at", "updated_at", *exclude})
            for r in s.exec(query)
        ]

    policy = s.get(StoryPolicy, pid)
    review = s.get(BookReview, pid)
    records = rows(StoryRecord)
    blocked = {
        r["memory_id"]
        for r in records
        if r["data"].get("origin") == "private-reference" or any("research" in ref for ref in r["data"]["refs"])
    }
    memories = [
        m
        for m in rows(Memory, "embedding", "recall_count", "last_recalled_at")
        if not m["agent_id"]
        and m["id"] not in blocked
        and m["kind"] in ("decision", "preference", "fact")
        and not m["source"].startswith(("research:", "message:"))
    ]
    return {
        "book": book.model_dump(mode="json", exclude={"created_at", "updated_at", "status"}),
        "chapters": rows(Chapter, "assigned_agent_id", "recovery_at", "last_write"),
        "codex": rows(CodexEntry, "image_media_id"),
        "links": rows(CodexLink),
        "threads": rows(PlotThread),
        "exceptions": rows(ContinuityExemption),
        "memories": memories,
        "records": [
            r
            for r in records
            if r["data"].get("origin") != "private-reference"
            and not any("research" in ref for ref in r["data"]["refs"])
        ],
        "protected": retention.withdrawn(s, pid),
        "release": pin(s, pid),
        "policy": policy.settings if policy else {},
        "review": review.preferences if review else {},
    }


def prepare(s: Session, book: Project, req: Proposal):
    pid = book.id
    rows = {r.variant: r for r in s.exec(select(WorldTimeline).where(WorldTimeline.project_id == pid))}
    base = rows.get(req.variant)
    if not base and req.variant == "main":
        linked = pin(s, pid)
        release = s.get(UniverseRelease, linked) if linked else None
        seed = release.config.get("world") if release else None
        base = WorldTimeline(id="empty", project_id=pid, variant="main", revision=0, data=seed or {})
    if (
        not base
        or base.revision != req.revision
        or base.perspective_revision != req.perspective_revision
        or req.release_id != pin(s, pid)
        or (req.alternative and req.alternative not in rows)
    ):
        raise HTTPException(409, "Review the current release and timeline again.")
    source = rows[req.alternative] if req.alternative else base
    world = World.model_validate(base.data)
    anchors = chronology.anchors(s.exec(select(Chapter).where(Chapter.project_id == pid)).all())
    point = req.point
    if point.event:
        if point.event not in {e.id for e in world.events}:
            raise HTTPException(422, "Select a base event.")
    elif point.chapter not in anchors or (point.scene and point.scene not in anchors[point.chapter][1]):
        raise HTTPException(422, "Select a current chapter or scene.")
    candidate, choices = impact.propose(world, World.model_validate(source.data), req)
    if any(e.chapter and e.chapter not in anchors for e in candidate.events):
        raise HTTPException(422, "Repair missing chapter links in Timeline before branching.")
    changes, records = impact.compare(world, candidate, base.perspectives, req.withdraw, anchors)
    state = snapshot(s, book)
    confirmation = digest([req.model_dump(), state, base.model_dump(), source.model_dump()])
    result = {
        "confirmation": confirmation,
        "choices": choices,
        "effects": changes,
        "chapters": len(state["chapters"]),
        "protected": state["protected"],
        "memories": len(state["memories"]),
    }
    return result, state, candidate, records, base


def reanchor(data: dict, records: dict, ids: dict):
    for e in data["events"]:
        if e["chapter"]:
            e["chapter"] = ids.get(e["chapter"], e["chapter"])
    for record in records.values():
        for anchor in record["anchor"]:
            if anchor and anchor.get("chapter") in ids:
                anchor["chapter"] = ids[anchor["chapter"]]


def create(s: Session, book: Project, req: Proposal, confirmation: str) -> str:
    report, state, candidate, records, base = prepare(s, book, req)
    if confirmation != report["confirmation"]:
        raise HTTPException(409, "The book or proposal changed. Preview again.")
    child = Project(**{**state["book"], "id": new_id(), "title": req.title})
    s.add(child)
    s.flush()
    pid = child.id
    if req.release_id:
        s.add(UniverseMembership(project_id=pid, release_id=req.release_id))
    if state["protected"]:
        s.add(ProjectAccess(project_id=pid))
    if state["policy"]:
        s.add(StoryPolicy(project_id=pid, settings=state["policy"]))
    if state["review"]:
        # New books never opt into automatic release updates through inheritance.
        prefs = {uid: {**settings, "mode": "pinned", "history": []} for uid, settings in state["review"].items()}
        s.add(BookReview(project_id=pid, preferences=prefs))

    def clone(group, model):
        ids = {}
        for row in state[group]:
            new = model(**{**row, "id": new_id(), "project_id": pid})
            ids[row["id"]] = new.id
            s.add(new)
        return ids

    chapters = clone("chapters", Chapter)
    codex = clone("codex", CodexEntry)
    clone("threads", PlotThread)
    clone("exceptions", ContinuityExemption)
    memory_ids = {m["id"]: new_id() for m in state["memories"]}
    for m in state["memories"]:
        s.add(
            Memory(
                **{
                    **m,
                    "id": memory_ids[m["id"]],
                    "project_id": pid,
                    "superseded_by": memory_ids.get(m["superseded_by"]),
                }
            )
        )
    s.flush()
    for link in state["links"]:
        if link["source_id"] in codex and link["target_id"] in codex:
            s.add(
                CodexLink(
                    **{
                        **link,
                        "id": new_id(),
                        "project_id": pid,
                        "source_id": codex[link["source_id"]],
                        "target_id": codex[link["target_id"]],
                    }
                )
            )
    for record in state["records"]:
        data = deepcopy(record["data"])
        for ref in data["refs"]:
            if "chapter" in ref:
                ref["chapter"] = chapters.get(ref["chapter"], "missing")
        data["depends"] = [memory_ids.get(mid, "missing") for mid in data["depends"]]
        s.add(StoryRecord(project_id=pid, data=data, memory_id=memory_ids.get(record["memory_id"])))
    draft = candidate.model_dump()
    reanchor(draft, records, chapters)
    s.add(
        WorldTimeline(
            project_id=pid,
            variant="main",
            revision=1,
            data=draft,
            perspectives=records,
            perspective_revision=int(bool(records)),
        )
    )
    s.add(
        StoryBranch(
            project_id=pid,
            parent_id=book.id,
            confirmation=confirmation,
            base={
                "proposal": req.model_dump(),
                "chapters": state["chapters"],
                "map": chapters,
                "world": base.data,
                "perspectives": base.perspectives,
            },
        )
    )
    return pid


def comparison(s: Session, branch: StoryBranch):
    base = deepcopy(branch.base)
    data = World.model_validate(base["world"]).model_dump()
    reanchor(data, base["perspectives"], base["map"])
    chapters = [
        Chapter(**{**c, "project_id": branch.project_id, "id": base["map"][c["id"]]}) for c in base["chapters"]
    ]
    current = s.exec(select(Chapter).where(Chapter.project_id == branch.project_id)).all()
    row = s.exec(
        select(WorldTimeline).where(WorldTimeline.project_id == branch.project_id, WorldTimeline.variant == "main")
    ).one()
    effects, _ = impact.compare(
        World.model_validate(data),
        World.model_validate(row.data),
        base["perspectives"],
        [],
        chronology.anchors(current),
        current=row.perspectives,
        frozen=chronology.anchors(chapters),
    )
    return {"effects": effects, "release_id": base["proposal"]["release_id"]}
