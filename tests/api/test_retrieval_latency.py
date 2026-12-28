"""Opt-in Docker latency matrix. Only the encoder and background workloads are synthetic."""
import json
import os
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from threading import Event

import pytest
from sqlalchemy import event, text
from sqlmodel import Session
from test_hybrid_search import PROFILE, root, search
from test_retrieval_scale import seed

from server.db import engine
from server.models import IndexGeneration
from server.services import pg_candidates, retrieval

pytestmark = pytest.mark.skipif(not os.getenv("NOVEL_OS_LATENCY_REPORT"), reason="explicit Docker latency run only")

# Reuse a bounded set of keys in a different book. Each batch commits visibly
# to PostgreSQL without changing the search book or publishing an index.
INGEST = text("""
    INSERT INTO memory (id, project_id, kind, content, source, importance, pinned,
                        created_at, recall_count, valid_from_chapter)
    SELECT 'load-' || i, :pid, 'fact', repeat('Synthetic log ', 32) || :batch,
           'author', 0.5, false, now(), 0, 0 FROM generate_series(1, 64) i
    ON CONFLICT (id) DO UPDATE SET content = excluded.content
""")
REBUILD = text("""
    INSERT INTO indexvector (id, project_id, generation_id, fingerprint, "values")
    SELECT 'load-' || i, :pid, :gid, encode(sha256(convert_to(i::text,'UTF8')), 'hex'),
           json_build_array(1, i, :batch) FROM generate_series(1, 256) i
    ON CONFLICT (id) DO UPDATE SET "values" = excluded."values"
""")


@contextmanager
def workload(condition, pid, gid):
    batches = []
    if condition == "idle":
        yield batches
        return
    stop = Event()
    ready = Event()

    def write():
        with engine().connect() as conn:
            while not stop.is_set():
                conn.execute(INGEST if condition == "ingest" else REBUILD,
                             {"pid": pid, "gid": gid, "batch": len(batches)})
                conn.commit()
                batches.append(time.perf_counter())
                ready.set()
                stop.wait(0.25)

    with ThreadPoolExecutor(max_workers=1) as pool:
        worker = pool.submit(write)
        try:
            assert ready.wait(15), "writer failed to start"
            yield batches
        finally:
            stop.set()
            worker.result()


@contextmanager
def measure_sql():
    # Count executions of the expensive statements, not just wall time.
    # A vector lookup can legitimately skip the exact scan on a shortlist hit.
    totals = {}

    def before(conn, cursor, statement, params, context, many):
        compiled = context.compiled
        if compiled is not None and compiled.statement is pg_candidates._NEAREST:
            context.phase = "nearest"
        elif compiled is not None and compiled.statement is pg_candidates._SNAPSHOT:
            context.phase = "snapshot"
        elif "SELECT m.id, m.content, m.kind, m.chapter" in statement:
            context.phase = "candidates"
        else:
            return
        context.started = time.perf_counter()

    def after(conn, cursor, statement, params, context, many):
        if hasattr(context, "phase"):
            elapsed = (time.perf_counter() - context.started) * 1000
            totals[context.phase] = round(totals.get(context.phase, 0) + elapsed, 2)

    db = engine()
    event.listen(db, "before_cursor_execute", before)
    event.listen(db, "after_cursor_execute", after)
    try:
        yield totals
    finally:
        event.remove(db, "before_cursor_execute", before)
        event.remove(db, "after_cursor_execute", after)


@pytest.mark.parametrize("size", [100000, 10000, 1000, 32])
def test_latency_matrix(client, project, isolated_database, monkeypatch, size):
    db = engine()
    assert db.url.database == "novel_os_test" and db.url.host == "127.0.0.1" and db.url.port == 55434
    assert isolated_database and isolated_database.startswith("novelos_test_")
    with db.connect() as conn:
        assert conn.scalar(text("SELECT current_schema()")) == isolated_database
    seed(project["id"], size)
    other = client.post("/api/projects", json={"title": "Background simulation"}).json()["id"]
    with Session(db) as session:
        shadow = IndexGeneration(project_id=other, kind="memory", profile=PROFILE)
        session.add(shadow)
        session.flush()
        gid = shadow.id
        session.commit()

    vectors = {"Moonstone": [1.0, 0.0, 0.0], "lighthouse": [0.8, 0.6, 0.0]}
    monkeypatch.setattr(retrieval, "encode", lambda s, pid, profile, query, **kw: vectors[query].copy())
    url = root(project)
    report = Path(os.environ["NOVEL_OS_LATENCY_REPORT"])
    with report.open("a", encoding="utf8") as out, measure_sql() as phases:
        for condition in ("idle", "ingest", "rebuild"):
            for mode in (("lexical",) if os.getenv("NOVEL_OS_LEXICAL_ONLY") == "1" else ("hybrid", "lexical")):
                for run in range(3):
                    # Discard pooled connections and their local shortlist. Leave
                    # PostgreSQL and OS page caches intact. No competing test suites.
                    db.dispose()
                    with workload(condition, other, gid) as batches:
                        for i in range(35):
                            query = ("Moonstone", "lighthouse")[((i + 1) // 2) % 2]
                            phases.clear()
                            writes = len(batches)
                            start = time.perf_counter()
                            row = {"size": size, "load": condition, "mode": mode, "session": run, "step": i,
                                       "query": query, "timestamp": time.time(), "ok": False}
                            try:
                                result = search(client, url, query, mode=mode, kind="memory")
                                assert result["hits"][0]["text"] == "Moonstone lighthouse"
                                assert not result["fallback"]
                                if mode == "hybrid":
                                    assert result["coverage"]["memory"] == "ready"
                                row["ok"] = True
                            finally:
                                row.update(ms=round((time.perf_counter() - start) * 1000, 2),
                                           writes=len(batches) - writes, sql=phases)
                                print(json.dumps(row), file=out, flush=True)
                        if condition != "idle":
                            assert len(batches) > 1
