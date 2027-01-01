"""Opt-in Docker drill with a production reuse worker and foreground exact reads."""
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import nullcontext
from pathlib import Path
from threading import Event

import pytest
from retrieval_contention import BatchGate, ScanPause, paired_searches
from retrieval_diagnostics import profile as profile_queries
from sqlalchemy import text
from sqlmodel import Session
from test_hybrid_search import PROFILE, root, search
from test_retrieval_latency import dense_fixture, measure_sql
from test_retrieval_scale import seed

from scripts.retrieval_latency import p95
from server.db import engine
from server.models import IndexGeneration
from server.services import index_jobs, index_pacing, pg_candidates, retrieval

pytestmark = pytest.mark.skipif(not os.getenv("NOVEL_OS_INDEXING_REPORT"), reason="explicit Docker indexing drill")


def test_indexing_under_search(client, project, isolated_database, monkeypatch):
    db = engine()
    diagnostic = os.getenv("NOVEL_OS_DIAGNOSTICS")
    contention = os.getenv("NOVEL_OS_CONTENTION") == "1"
    adaptive = os.getenv("NOVEL_OS_ADAPTIVE") == "1"
    assert not (contention and adaptive)
    assert not (contention or adaptive) or diagnostic
    assert db.url.host == "127.0.0.1" and db.url.port == 55434
    if diagnostic:
        assert re.fullmatch(r"novel_os_diag_[0-9a-f]{16}", diagnostic) and db.url.database == diagnostic
    else:
        assert db.url.database == "novel_os_test"
    assert isolated_database and isolated_database.startswith("novelos_test_")
    with Session(db) as s:
        assert s.scalar(text("SELECT current_schema()")) == isolated_database and pg_candidates.has_native(s)
    pid = project["id"]
    other = client.post("/api/projects", json={"title": "Refresh"}).json()["id"]
    profile = {**PROFILE, "dimension": 1024}
    parts, vectors, _ = dense_fixture(100000, 1024)
    seed(pid, 100000, profile=profile, dense_parts=parts)
    # The synthetic seed uses the corresponding memory ID for each unique vector.
    with Session(db) as s:
        source = IndexGeneration(project_id=other, kind="memory", profile=profile, status="active")
        s.add(source)
        s.flush()
        s.execute(text("""
            WITH copied AS (
                INSERT INTO indexvector (id, project_id, generation_id, fingerprint, "values")
                SELECT 'copy-' || id, :other, :gid, fingerprint, "values"
                FROM indexvector WHERE project_id = :pid ORDER BY id LIMIT 20000 RETURNING id
            )
            INSERT INTO memory (id, project_id, kind, content, source, importance, pinned,
                                created_at, recall_count, valid_from_chapter)
            SELECT c.id, :other, 'fact', m.content, 'author', 0.5, false, now(), 0, 0
              FROM copied c JOIN memory m ON m.id = substr(c.id, 6) AND m.project_id = :pid
        """), {"other": other, "gid": source.id, "pid": pid})
        s.commit()

    def encode(s, book, profile, query, *, background):
        assert not background and book == pid
        return vectors[query].copy()

    batches = index_jobs.staging_batches
    ready = Event()
    committed = []
    gate = BatchGate()
    pause = ScanPause(index_pacing.pause_for_search) if adaptive else None
    if pause:
        monkeypatch.setattr(index_pacing, "pause_for_search", pause.checkpoint)
        stage = index_jobs.stage_batch

        def count_commit(bind, pid, key, token, run_id, profile, source, action, batch, done, total):
            progress = stage(bind, pid, key, token, run_id, profile, source, action, batch, done, total)
            if progress is not None:
                committed.append(progress - done)
            return progress

        monkeypatch.setattr(index_jobs, "stage_batch", count_commit)

    def observe(*args):
        for action, batch, delay in batches(*args):
            assert action == "copy"
            yield action, batch, delay
            # The worker resumes this iterator only after commit and yield.
            if not pause:
                committed.append(len(batch))
            ready.set()
            if contention:
                gate.checkpoint()

    base = vectors["Moonstone"].copy()

    def lookup(key):
        vector = base.copy()
        vector[key] += 0.001
        vectors["Moonstone"] = retrieval.normalized(vector, 1024)
        return search(client, root(project), "Moonstone", mode="hybrid", kind="memory")

    monkeypatch.setattr(index_jobs, "staging_batches", observe)
    monkeypatch.setattr(retrieval, "encode", encode)
    warm = []
    report = Path(os.environ["NOVEL_OS_INDEXING_REPORT"])
    trace = profile_queries(db, report, os.getenv("NOVEL_OS_ANALYZE_FIRST") == "1") if diagnostic else nullcontext()
    with trace as plans, report.open("a", encoding="utf8") as out, ThreadPoolExecutor(max_workers=1) as pool:
        for run in range(3):
            db.dispose()
            ready.clear()
            committed.clear()
            with Session(db) as s:
                generation = IndexGeneration(project_id=other, kind="memory", profile=profile, progress={
                    "token": "drill", "total": 20000, "done": 0, "reused": 0, "calls": 0, "seconds": 0,
                })
                s.add(generation)
                s.flush()
                key = generation.id
                s.commit()
            worker = pool.submit(index_jobs.work(other, key, "drill"), "drill")
            try:
                assert ready.wait(60)
                offset = len(committed)
                start = time.perf_counter()
                with measure_sql() as phases:
                    if contention or adaptive:
                        paired_searches(run, gate, committed, ready, worker, lookup, phases, plans, out, pause)
                        continue
                    for step in range(35):
                        query = ("Moonstone", "lighthouse")[((step + 1) // 2) % 2]
                        # Both threads borrow pooled connections. Alternating
                        # only two vectors could hit an older connection's
                        # shortlist even on a changed query. Give each pair
                        # its own normalized vector and repeat it unchanged.
                        if step % 2:
                            vector = vectors[query].copy()
                            vector[step] += 0.001
                            vectors[query] = retrieval.normalized(vector, 1024)
                        phases.clear()
                        if diagnostic:
                            plans.clear()
                            started = time.time()
                        before = time.perf_counter()
                        result = search(client, root(project), query, mode="hybrid", kind="memory")
                        ms = round(1000 * (time.perf_counter() - before), 2)
                        assert result["hits"][0]["text"] == "Moonstone lighthouse"
                        assert result["coverage"]["memory"] == "ready" and not result["fallback"]
                        assert not worker.done()
                        if step % 2:
                            assert "nearest" in phases
                        if step:
                            warm.append(ms)
                        row = {"session": run, "step": step, "ms": ms, "sql": phases}
                        if diagnostic:
                            if "nearest" in phases:
                                assert any(p["phase"] == "nearest" for p in plans)
                            row.update(started=started, plans=plans)
                        print(json.dumps(row), file=out, flush=True)
                seconds = time.perf_counter() - start
                sizes = committed[offset:]
                assert sizes and min(sizes) < max(sizes)
                print(json.dumps({"session": run, "rows": sum(sizes), "batches": len(sizes), "seconds": seconds,
                                      "rows_per_second": sum(sizes) / seconds, "sizes": sorted(set(sizes))}), file=out)
            finally:
                try:
                    with Session(db) as s:
                        state = index_jobs.control(s, other, key, "cancel")
                        assert state["status"] == "cancelled"
                finally:
                    gate.enabled.set()
                assert worker.result()["status"] == "stopped"
        if contention or adaptive:
            return
        assert len(warm) == 102
        print(json.dumps({"warm": len(warm), "p95_ms": p95(warm)}), file=out)
