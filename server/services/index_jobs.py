"""Side-by-side exact indexes. Never hold a write transaction over an encoder call."""

import math
import time
from contextlib import nullcontext
from itertools import groupby

from fastapi import HTTPException
from sqlalchemy import delete, text, update
from sqlmodel import Session, col, select

from .. import jobs
from ..db import engine
from ..models import IndexGeneration, IndexVector, Project, Run
from ..models.base import new_id
from . import access, index_pacing
from . import retrieval as ret


def lock(s: Session, pid: str):
    s.execute(update(Project).where(col(Project.id) == pid).values(title=Project.title))
    if not s.get(Project, pid):
        raise HTTPException(404, "Book unavailable.")
    access.legacy_only(s, pid)


def corpus(s: Session, pid: str, profile: ret.Profile) -> dict[str, str]:
    access.legacy_only(s, pid)
    query = ret.Query(query="index", kind=profile.kind)
    return {d.fingerprint: d.body for d in ret.documents(s, pid, query, for_index=True) if d.embed}


def generations(s: Session, pid: str) -> list[IndexGeneration]:
    return list(s.exec(select(IndexGeneration).where(IndexGeneration.project_id == pid)
                       .order_by(col(IndexGeneration.created_at).desc())))


def fingerprints(s: Session, g: IndexGeneration) -> set[str]:
    return set(s.exec(select(IndexVector.fingerprint).where(
        IndexVector.project_id == g.project_id, IndexVector.generation_id == g.id)))


def copy_batch(s: Session, g: IndexGeneration, source: str, batch: list[str]):
    """Reuse only requested fingerprints from the same project and profile."""
    pid = g.project_id
    active = ret.active(s, pid, g.kind)
    if not active or active.id != source or active.profile != g.profile:
        raise ValueError("Source index changed.")
    if s.get_bind().dialect.name == "postgresql":
        # One statement and one transition trigger per batch. Leave wide JSON
        # in PostgreSQL and let the generated native projection follow it.
        rows = s.execute(text("""
            INSERT INTO indexvector (id, project_id, generation_id, fingerprint, "values")
            SELECT b.id, v.project_id, :target, v.fingerprint, v."values"
              FROM unnest(CAST(:ids AS varchar[]), CAST(:keys AS varchar[])) AS b(id, fingerprint)
              JOIN indexvector v ON v.fingerprint = b.fingerprint
             WHERE v.project_id = :pid AND v.generation_id = :source
            RETURNING fingerprint
        """), {"ids": [new_id() for _ in batch], "keys": batch,
               "pid": pid, "source": source, "target": g.id})
        copied = set(rows.scalars())
    else:
        copied = set()
        for key, vector in s.exec(select(IndexVector.fingerprint, IndexVector.values).where(
                IndexVector.project_id == pid, IndexVector.generation_id == source,
                col(IndexVector.fingerprint).in_(batch))):
            s.add(IndexVector(project_id=pid, generation_id=g.id, fingerprint=key, values=vector))
            copied.add(key)
    if copied != set(batch):
        raise ValueError("Incomplete reuse batch.")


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
            indexed = fingerprints(s, g)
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
    indexed = fingerprints(s, g)
    if not expected or indexed != expected or set(corpus(s, g.project_id, profile)) != expected:
        raise ValueError("Corpus changed.")
    validate_vectors(s, g, indexed, profile)


def validate_vectors(s: Session, g: IndexGeneration, indexed: set[str], profile: ret.Profile):
    if not indexed or profile.kind != g.kind:
        raise ValueError("Invalid index profile.")
    # Validate all persisted values, without materializing an entire generation
    # of Python floats or holding two additional copies during a refresh.
    first = min(indexed)
    sample = None
    remaining = indexed.copy()
    query = select(IndexVector.fingerprint, IndexVector.values).where(
        IndexVector.project_id == g.project_id, IndexVector.generation_id == g.id
    ).execution_options(yield_per=64)
    for key, vector in s.exec(query):
        remaining.remove(key)
        if key == first:
            sample = vector
        ret.normalized(vector, profile.dimension)
        if not math.isclose(math.hypot(*vector), 1.0, abs_tol=1e-6):
            raise ValueError("Stored vector is not normalized.")
    if remaining or sample is None:
        raise ValueError("Incomplete index.")
    similarity = ret.exact(s, g, {first}, sample).get(first, 0)
    if not math.isfinite(similarity) or similarity < 0.999:
        raise ValueError("Exact lookup failed.")


def staging_batches(expected: set[str], existing: set[str], reuse: set[str], dimension: int):
    missing = expected - existing
    for action, keys in (("delete", existing - expected), ("copy", missing & reuse), ("encode", missing - reuse)):
        pending = sorted(keys)
        offset = 0
        while offset < len(pending):
            limit, delay = index_pacing.limits(dimension)
            size = 1 if action == "encode" else limit
            yield action, pending[offset:offset + size], delay
            offset += size
            if action in ("copy", "delete") and offset < len(pending):
                # The previous transaction has committed and the normal yield
                # has elapsed. Recheck pressure before sizing the next batch.
                index_pacing.pause_for_search()


def stage_batch(bind, pid: str, key: str, token: str, run_id: str, profile: ret.Profile,
                source: str, action: str, batch: list[str], done: int, total: int) -> int | None:
    """Commit rows and their checkpoint together, or stop on a stale build token."""
    jobs.check(run_id)
    elapsed = 0.0
    vector = None
    if action == "encode":
        # Keep each provider result durable before the next call.
        started = time.monotonic()
        with Session(engine()) as s:
            if not current(s, pid, key, token):
                return None
            value = corpus(s, pid, profile)[batch[0]]
            vector = ret.encode(s, pid, profile, value, background=True)
        elapsed = time.monotonic() - started
    with Session(bind) as s:
        lock(s, pid)
        index_pacing.writer(s)
        g = current(s, pid, key, token)
        if not g:
            return None
        jobs.check(run_id)
        if action == "copy":
            copy_batch(s, g, source, batch)
        elif action == "encode":
            if vector is None:
                raise ValueError("Missing encoder output.")
            s.add(IndexVector(project_id=pid, generation_id=key, fingerprint=batch[0], values=vector))
        else:
            s.execute(delete(IndexVector).where(col(IndexVector.generation_id) == key,
                      col(IndexVector.fingerprint).in_(batch)))
        if action != "delete":
            done += len(batch)
        p = g.progress
        g.progress = {**p, "done": done, "total": total,
                      "reused": p["reused"] + (len(batch) if action == "copy" else 0),
                      "calls": p["calls"] + int(action == "encode"), "seconds": p["seconds"] + elapsed}
        jobs.check(run_id)
        s.commit()
    return done


def work(pid: str, key: str, token: str):
    def run(run_id: str) -> dict:
        try:
            with Session(engine()) as s:
                g = current(s, pid, key, token)
                if not g:
                    return {"status": "stopped"}
                profile = ret.Profile(**g.profile)
                expected = set(corpus(s, pid, profile))
                existing = fingerprints(s, g)
                old = ret.active(s, pid, g.kind)
                source = ""
                reuse: set[str] = set()
                if old and old.profile == g.profile:
                    source = old.id
                    reuse = fingerprints(s, old)
            done = len(existing & expected)
            db = engine()
            batches = staging_batches(expected, existing, reuse, profile.dimension)
            for encoding, phase in groupby(batches, key=lambda item: item[0] == "encode"):
                # Reuse one PostgreSQL connection across copy/delete batches so
                # staging does not rotate foreground connection-local caches.
                # Commit each batch independently and return the connection
                # before the first provider call, even on early exit or failure.
                pin = not encoding and db.dialect.name == "postgresql"
                with db.connect() if pin else nullcontext(db) as bind:
                    for action, batch, delay in phase:
                        done = stage_batch(bind, pid, key, token, run_id, profile, source, action,
                                           batch, done, len(expected))
                        if done is None:
                            return {"status": "stopped"}
                        time.sleep(delay)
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
