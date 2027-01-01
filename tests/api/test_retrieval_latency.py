"""Opt-in Docker latency matrix. Only the encoder and background workloads are synthetic."""
import json
import math
import os
import random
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
WIDE_REBUILD = text("""
    INSERT INTO indexvector (id, project_id, generation_id, fingerprint, "values")
    SELECT 'load-' || i, :pid, :gid, encode(sha256(convert_to(i::text,'UTF8')), 'hex'), body
    FROM generate_series(1, 256) i
    JOIN pg_temp.write_samples ON n = 1 + mod(i + :batch, 256)
    ON CONFLICT (id) DO UPDATE SET "values" = excluded."values"
""")


def dense_fixture(size, dimension):
    rng = random.Random(42)

    def unit(width, scale=1.0):
        values = [rng.uniform(-1, 1) for _ in range(width)]
        factor = scale / math.sqrt(sum(value * value for value in values))
        return [round(value * factor, 7) for value in values]

    target = unit(dimension)
    noise = unit(dimension)
    changed = [round((x + 0.1 * y) / math.sqrt(1.01), 7) for x, y in zip(target, noise, strict=True)]
    side = math.ceil(math.sqrt(size))
    left = [json.dumps(unit(dimension // 2, math.sqrt(0.5)))[:-1] for _ in range(side)]
    right = [json.dumps(unit(dimension // 2, math.sqrt(0.5)))[1:] for _ in range(side)]
    return (left, right, json.dumps(target)), {"Moonstone": target, "lighthouse": changed}, [
        json.dumps(unit(dimension)) for _ in range(256)
    ]


@contextmanager
def workload(condition, pid, gid, samples=None):
    batches = []
    if condition == "idle":
        yield batches
        return
    stop = Event()
    ready = Event()

    def write():
        with engine().connect() as conn:
            statement = INGEST if condition == "ingest" else REBUILD
            if condition == "rebuild" and samples:
                conn.execute(text("""
                    CREATE TEMP TABLE write_samples AS
                    SELECT n, v::json AS body FROM unnest(CAST(:samples AS text[])) WITH ORDINALITY f(v, n)
                """), {"samples": samples})
                statement = WIDE_REBUILD
            while not stop.is_set():
                conn.execute(statement, {"pid": pid, "gid": gid, "batch": len(batches)})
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
        if compiled is not None and any(compiled.statement is q for q in (
            pg_candidates._NEAREST, pg_candidates._RANK_FIRST,
        )):
            context.phase = "nearest"
        elif compiled is not None and any(compiled.statement is probe for probe in (
            pg_candidates._PRESENT, pg_candidates._HAS_VECTORS, pg_candidates._PRESENT_FALLBACK,
        )):
            context.phase = "present"
        elif compiled is not None and any(compiled.statement is statement for statement in (
            pg_candidates._SNAPSHOT, pg_candidates._HAS_REVISIONS, pg_candidates._PROJECT_VIEW, pg_candidates._COUNTS,
        )):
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
    dimension = int(os.getenv("NOVEL_OS_LATENCY_DIMENSION", "3"))
    assert dimension in (3, 768, 1024)
    profile = {**PROFILE, "dimension": dimension}
    parts = samples = None
    vectors = {"Moonstone": [1.0, 0.0, 0.0], "lighthouse": [0.8, 0.6, 0.0]}
    if dimension != 3:
        parts, vectors, samples = dense_fixture(size, dimension)
    seed(project["id"], size, profile=profile, dense_parts=parts)
    other = client.post("/api/projects", json={"title": "Background simulation"}).json()["id"]
    with Session(db) as session:
        if parts:
            assert pg_candidates.has_native(session)
            count, valid = session.execute(text("""
                SELECT count(*), count(*) FILTER (WHERE public.vector_dims(embedding) = :d)
                FROM indexvector WHERE project_id = :pid
            """), {"pid": project["id"], "d": dimension}).one()
            assert count == valid == size - (size - 1) // 10
        heap = session.scalar(text("SELECT pg_relation_size('indexvector')"))
        storage = session.scalar(text("SELECT pg_total_relation_size('indexvector')"))
        shadow = IndexGeneration(project_id=other, kind="memory", profile=profile)
        session.add(shadow)
        session.flush()
        gid = shadow.id
        session.commit()

    def encode(s, pid, profile, query, **kwargs):
        assert profile.dimension == dimension
        return vectors[query].copy()

    monkeypatch.setattr(retrieval, "encode", encode)
    url = root(project)
    nearest = pg_candidates.Scope.nearest
    cache_hits = []

    def observe(scope, *args, **kwargs):
        result = nearest(scope, *args, **kwargs)
        cache_hits.append(scope.nearest_cache_hit)
        return result

    monkeypatch.setattr(pg_candidates.Scope, "nearest", observe)
    report = Path(os.environ["NOVEL_OS_LATENCY_REPORT"])
    with report.open("a", encoding="utf8") as out, measure_sql() as phases:
        for condition in ("idle", "ingest", "rebuild"):
            for mode in (("lexical",) if os.getenv("NOVEL_OS_LEXICAL_ONLY") == "1" else ("hybrid", "lexical")):
                for run in range(3):
                    # Discard pooled connections and their local shortlist. Leave
                    # PostgreSQL and OS page caches intact. No competing test suites.
                    db.dispose()
                    with workload(condition, other, gid, samples) as batches:
                        for i in range(35):
                            query = ("Moonstone", "lighthouse")[((i + 1) // 2) % 2]
                            phases.clear()
                            cache_hits.clear()
                            writes = len(batches)
                            start = time.perf_counter()
                            row = {"size": size, "load": condition, "mode": mode, "session": run, "step": i,
                                   "dimension": dimension, "native_verified": parts is not None,
                                   "relation_bytes": storage, "heap_bytes": heap,
                                   "query": query, "timestamp": time.time(), "ok": False}
                            try:
                                result = search(client, url, query, mode=mode, kind="memory")
                                assert result["hits"][0]["text"] == "Moonstone lighthouse"
                                assert not result["fallback"]
                                if mode == "hybrid":
                                    assert result["coverage"]["memory"] == "ready"
                                    row["nearest_cache_hit"] = cache_hits == [True]
                                    if parts and size >= 1000:
                                        assert "nearest" in phases or (i >= 2 and row["nearest_cache_hit"])
                                row["ok"] = True
                            finally:
                                row.update(ms=round((time.perf_counter() - start) * 1000, 2),
                                           writes=len(batches) - writes, sql=phases)
                                print(json.dumps(row), file=out, flush=True)
                        if condition != "idle":
                            assert len(batches) > 1
