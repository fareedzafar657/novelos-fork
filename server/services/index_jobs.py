"""Side-by-side exact indexes. Never hold a write transaction over an encoder call."""

import math
import time

from fastapi import HTTPException
from sqlalchemy import delete, update
from sqlmodel import Session, col, select

from .. import jobs
from ..db import engine
from ..models import IndexGeneration, IndexVector, Project, Run
from ..models.base import new_id
from . import access
from . import retrieval as ret


def lock(s: Session, pid: str):
    s.execute(update(Project).where(col(Project.id) == pid).values(title=Project.title))
    if not s.get(Project, pid):
        raise HTTPException(404, "Book unavailable.")
    access.legacy_only(s, pid)


def corpus(s: Session, pid: str, profile: ret.Profile) -> dict[str, str]:
    access.legacy_only(s, pid)
    query = ret.Query(query="index", kind=profile.kind)
    return {d.fingerprint: d.body for d in ret.documents(s, pid, query) if d.embed}


def generations(s: Session, pid: str) -> list[IndexGeneration]:
    return list(s.exec(select(IndexGeneration).where(IndexGeneration.project_id == pid)
                       .order_by(col(IndexGeneration.created_at).desc())))


def vectors(s: Session, g: IndexGeneration) -> dict:
    return {r.fingerprint: r.values for r in s.exec(select(IndexVector).where(
        IndexVector.project_id == g.project_id, IndexVector.generation_id == g.id))}


def describe(g: IndexGeneration) -> dict:
    p = g.progress
    left = max(0, p["total"] - p["done"])
    return {"id": g.id, "status": g.status, "profile": g.profile, "created": g.created_at.isoformat(),
            "total": p["total"], "done": p["done"], "reused": p["reused"], "reason": p.get("reason", ""),
            "eta": round(left * p["seconds"] / p["calls"]) if p["calls"] and g.status == "building" else None}


def switch(s: Session, g: IndexGeneration):
    for other in generations(s, g.project_id):
        if other.kind != g.kind or other.id == g.id:
            continue
        if other.status == "active":
            other.status = "previous"
        elif other.status == "previous":
            s.delete(other)
    g.status = "active"


def launch(s: Session, g: IndexGeneration) -> dict:
    token = new_id()
    g.status = "building"
    g.progress = {**g.progress, "token": token, "reason": ""}
    s.add(g)
    info = describe(g)
    pid, key = g.project_id, g.id
    s.commit()
    run = jobs.submit(pid, "index", work(pid, key, token), input={"generation": key, "token": token},
                      checkpoint={"generation": key})
    return {**info, "run": run.id}


def build(s: Session, pid: str, profile: ret.Profile) -> dict:
    lock(s, pid)
    for row in generations(s, pid):
        if row.kind != profile.kind:
            continue
        if row.status in ("building", "paused"):
            raise HTTPException(409, "Finish or cancel the current build first.")
        if row.status in ("cancelled", "failed"):
            s.delete(row)
    size = len(corpus(s, pid, profile))
    if not size:
        raise HTTPException(409, "No eligible text. Check approvals and source embedding rights.")
    g = IndexGeneration(project_id=pid, kind=profile.kind, profile=profile.model_dump(),
                        progress={"total": size, "done": 0, "calls": 0, "seconds": 0, "reused": 0})
    return launch(s, g)


def control(s: Session, pid: str, key: str, action: str) -> dict:
    lock(s, pid)
    g = s.get(IndexGeneration, key)
    if not g or g.project_id != pid:
        raise HTTPException(404, "Unknown index.")
    if action == "rollback" and g.status == "previous":
        if any(x.kind == g.kind and x.status == "building" for x in generations(s, pid)):
            raise HTTPException(409, "Pause the current build before rollback.")
        # A previous generation may cover a different corpus. Check its own
        # snapshot here. Search still filters it against current permissions.
        try:
            indexed = vectors(s, g)
            if len(indexed) != g.progress["total"]:
                raise ValueError("Incomplete snapshot.")
            validate_vectors(s, g, indexed, ret.Profile(**g.profile))
        except (ValueError, OverflowError, TypeError, KeyError) as exc:
            raise HTTPException(409, "Previous index failed validation. Rebuild it instead.") from exc
        switch(s, g)
    elif action == "pause" and g.status == "building":
        g.status = "paused"
    elif action == "cancel" and g.status in ("building", "paused", "failed"):
        g.status = "cancelled"
        s.execute(delete(IndexVector).where(col(IndexVector.generation_id) == key))
        g.progress = {**g.progress, "done": 0, "reused": 0, "calls": 0, "seconds": 0}
    elif action == "resume" and g.status in ("paused", "failed", "cancelled"):
        return launch(s, g)
    else:
        raise HTTPException(409, "The index state changed. Refresh and try again.")
    result = describe(g)
    s.commit()
    return result


def current(s: Session, pid: str, key: str, token: str) -> IndexGeneration | None:
    row = s.get(IndexGeneration, key)
    if row and row.project_id == pid and row.status == "building" and row.progress["token"] == token:
        return row
    return None


def validate(s: Session, g: IndexGeneration, expected: set[str], profile: ret.Profile):
    indexed = vectors(s, g)
    if not expected or set(indexed) != expected or set(corpus(s, g.project_id, profile)) != expected:
        raise ValueError("Corpus changed.")
    validate_vectors(s, g, indexed, profile)


def validate_vectors(s: Session, g: IndexGeneration, indexed: dict, profile: ret.Profile):
    if not indexed or profile.kind != g.kind:
        raise ValueError("Invalid index profile.")
    for vector in indexed.values():
        ret.normalized(vector, profile.dimension)
        if not math.isclose(math.hypot(*vector), 1.0, abs_tol=1e-6):
            raise ValueError("Stored vector is not normalized.")
    first = min(indexed)
    similarity = ret.exact(s, g, {first}, indexed[first]).get(first, 0)
    if not math.isfinite(similarity) or similarity < 0.999:
        raise ValueError("Exact lookup failed.")


def work(pid: str, key: str, token: str):
    def run(run_id: str) -> dict:
        try:
            with Session(engine()) as s:
                g = current(s, pid, key, token)
                if not g:
                    return {"status": "stopped"}
                profile = ret.Profile(**g.profile)
                expected = set(corpus(s, pid, profile))
                existing = vectors(s, g)
                old = ret.active(s, pid, g.kind)
                reuse = vectors(s, old) if old and old.profile == g.profile else {}
                obsolete = existing.keys() - expected
                if obsolete:
                    for batch in ret.fingerprint_batches(s, obsolete):
                        s.execute(delete(IndexVector).where(col(IndexVector.generation_id) == key,
                                  col(IndexVector.fingerprint).in_(batch)))
                    s.commit()
            for fingerprint in sorted(expected - existing.keys()):
                jobs.check(run_id)
                started = time.monotonic()
                hit = fingerprint in reuse
                with Session(engine()) as s:
                    if not current(s, pid, key, token):
                        return {"status": "stopped"}
                    if hit:
                        vector = reuse[fingerprint]
                    else:
                        value = corpus(s, pid, profile)[fingerprint]
                        vector = ret.encode(s, pid, profile, value, background=True)
                with Session(engine()) as s:
                    lock(s, pid)
                    g = current(s, pid, key, token)
                    if not g:
                        return {"status": "stopped"}
                    jobs.check(run_id)
                    # This row stays private to staging. Revalidate the complete scope before activation.
                    s.add(IndexVector(project_id=pid, generation_id=key, fingerprint=fingerprint, values=vector))
                    existing[fingerprint] = vector
                    p = g.progress
                    g.progress = {**p, "done": len(existing.keys() & expected), "total": len(expected),
                                  "reused": p["reused"] + int(hit), "calls": p["calls"] + int(not hit),
                                  "seconds": p["seconds"] + (0 if hit else time.monotonic() - started)}
                    s.commit()
                time.sleep(0.025)
            with Session(engine()) as s:
                lock(s, pid)
                g = current(s, pid, key, token)
                if not g:
                    return {"status": "stopped"}
                validate(s, g, expected, profile)
                jobs.check(run_id)
                switch(s, g)
                g.progress = {**g.progress, "done": len(expected), "total": len(expected)}
                s.commit()
            return {"status": "active", "generation": key}
        except Exception as exc:
            from .dispatch_policy import Denied

            with Session(engine()) as s:
                g = current(s, pid, key, token)
                if g:
                    g.status = "paused" if isinstance(exc, (Denied, jobs.Cancelled)) else "failed"
                    reason = "Check permissions and budget." if isinstance(exc, Denied) else "Review model, dimensions and current evidence."
                    g.progress = {**g.progress, "reason": reason}
                    s.commit()
            if isinstance(exc, jobs.Cancelled):
                raise
            raise ValueError("Index paused or failed. See index status.") from None
    return run


def recover(s: Session):
    """Make orphaned builds resumable even if the server stopped between creation and dispatch."""
    live = {(r.project_id, r.input.get("generation"), r.input.get("token")) for r in
            s.exec(select(Run).where(Run.task == "index", col(Run.status).in_(["queued", "running"])))}
    for g in s.exec(select(IndexGeneration).where(IndexGeneration.status == "building")):
        if (g.project_id, g.id, g.progress["token"]) not in live:
            g.status = "paused"
            g.progress = {**g.progress, "reason": "Interrupted. Resume from saved vectors."}


jobs.register("index", lambda r: work(r.project_id, r.input["generation"], r.input["token"]),
              lambda r: bool(r.input.get("generation") and r.input.get("token")))
