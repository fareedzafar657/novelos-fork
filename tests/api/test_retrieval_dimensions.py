"""Dense synthetic vectors at local encoder widths. A sensitivity probe, not a p95 run."""
import json
import math
import os
import random
import time
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlmodel import Session
from test_hybrid_search import root, search
from test_retrieval_latency import measure_sql
from test_retrieval_scale import seed

from server.db import engine
from server.services import retrieval

pytestmark = pytest.mark.skipif(
    not os.getenv("NOVEL_OS_DIMENSIONS_REPORT"), reason="explicit Docker dimensions probe only"
)


def dense(values):
    length = math.sqrt(sum(x * x for x in values))
    return [round(x / length, 7) for x in values]


@pytest.mark.parametrize("dimension", [768, 1024])
@pytest.mark.parametrize("size", [1000, 10000, 100000])
def test_dimensions(client, project, isolated_database, monkeypatch, size, dimension):
    db = engine()
    assert db.url.database == "novel_os_test" and db.url.host == "127.0.0.1" and db.url.port == 55434
    assert isolated_database and isolated_database.startswith("novelos_test_")
    with db.connect() as conn:
        assert conn.scalar(text("SELECT current_schema()")) == isolated_database
    pid = project["id"]
    seed(pid, size)
    rng = random.Random(42)
    samples = [dense([rng.uniform(-1, 1) for _ in range(dimension)]) for _ in range(65)]
    queries = {
        "Moonstone": samples[0],
        "lighthouse": dense([a + b * 0.1 for a, b in zip(samples[0], samples[1], strict=True)]),
    }
    with Session(db) as session:
        session.execute(text("""
            UPDATE indexgeneration SET profile = jsonb_set(profile::jsonb, '{dimension}',
                to_jsonb(CAST(:width AS integer))) WHERE project_id = :pid
        """), {"pid": pid, "width": dimension})
        # Expand a small deterministic palette on the server. Preserve source
        # fingerprints and the original duplicate distribution.
        session.execute(text("""
            UPDATE indexvector v SET "values" = sample.body::json
              FROM unnest(CAST(:palette AS text[])) WITH ORDINALITY AS sample(body, n)
             WHERE v.project_id = :pid
               AND sample.n = CASE WHEN v.id = :target THEN 1 ELSE 2 + mod(v.id::int, 64) END
        """), {"pid": pid, "target": str(size), "palette": [json.dumps(v) for v in samples]})
        session.commit()
        storage = session.scalar(text("SELECT pg_total_relation_size('indexvector')"))

    def encode(s, pid, profile, query, **kwargs):
        assert profile.dimension == dimension
        return queries[query].copy()

    monkeypatch.setattr(retrieval, "encode", encode)
    db.dispose()
    report = Path(os.environ["NOVEL_OS_DIMENSIONS_REPORT"])
    with report.open("a", encoding="utf8") as out, measure_sql() as phases:
        for label, query in [("first", "Moonstone"), ("changed", "lighthouse"), ("repeat", "lighthouse")]:
            phases.clear()
            start = time.perf_counter()
            result = search(client, root(project), query, mode="hybrid", kind="memory")
            ms = round((time.perf_counter() - start) * 1000, 2)
            assert result["hits"][0]["text"] == "Moonstone lighthouse"
            assert not result["fallback"] and result["coverage"]["memory"] == "ready"
            print(json.dumps(dict(size=size, dimension=dimension, request=label, ms=ms,
                                  sql=phases, relation_bytes=storage)), file=out, flush=True)



def test_vector_representation(client, isolated_database):
    """Hold scores, row count and access order constant while changing storage."""
    db = engine()
    assert db.url.database == "novel_os_test" and db.url.host == "127.0.0.1" and db.url.port == 55434
    assert isolated_database and isolated_database.startswith("novelos_test_")
    rng = random.Random(42)
    palette = [json.dumps(dense([rng.uniform(-1, 1) for _ in range(768)])) for _ in range(65)]
    statements = {
        "json": text("""
            SELECT id, raw::text::public.vector OPERATOR(public.<=>) CAST(:q AS public.vector) AS distance
            FROM pg_temp.latency_vectors ORDER BY distance, id LIMIT 120
        """),
        "native": text("""
            SELECT id, embedding OPERATOR(public.<=>) CAST(:q AS public.vector) AS distance
            FROM pg_temp.latency_vectors ORDER BY distance, id LIMIT 120
        """),
    }
    results = []
    with db.connect() as conn:
        assert conn.scalar(text("SELECT current_schema()")) == isolated_database
        conn.execute(text("""
            CREATE TEMP TABLE latency_vectors ON COMMIT DROP AS
            SELECT i AS id, sample.body::json AS raw, sample.body::public.vector AS embedding
              FROM generate_series(1, 10000) i
              JOIN unnest(CAST(:palette AS text[])) WITH ORDINALITY AS sample(body, n)
                ON sample.n = 1 + mod(i, 65)
        """), {"palette": palette})
        for i in range(5):
            rows = {}
            timings = {}
            for key in (["native", "json"] if i % 2 else ["json", "native"]):
                start = time.perf_counter()
                rows[key] = conn.execute(statements[key], {"q": palette[i]}).all()
                timings[key] = round((time.perf_counter() - start) * 1000, 2)
            assert len(rows["json"]) == 120 and rows["native"] == rows["json"]
            results.append(timings)
    path = Path(os.environ["NOVEL_OS_DIMENSIONS_REPORT"]).with_suffix(".comparison.json")
    path.write_text(json.dumps(results, indent=2), encoding="utf8")
