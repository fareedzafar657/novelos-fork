"""Docker-only synthetic retrieval probes. No real encoder or model route."""
import json
import math
import os
import statistics
import time

import pytest
from sqlalchemy import text
from sqlmodel import Session
from test_hybrid_search import PROFILE, root, search

from server.db import engine
from server.models import IndexGeneration
from server.services import retrieval

pytestmark = pytest.mark.skipif(os.getenv("NOVEL_OS_DOCKER_DRILL") != "1", reason="explicit Docker drill only")


def seed(pid, size):
    # Build fixture rows server-side so the measurement excludes model loading
    # and per-item HTTP setup. Every tenth passage repeats its predecessor.
    with Session(engine()) as s:
        assert s.get_bind().dialect.name == "postgresql"
        generation = IndexGeneration(project_id=pid, kind="memory", profile=PROFILE, status="active")
        s.add(generation)
        s.flush()
        params = {"size": size, "pid": pid, "gid": generation.id}
        s.execute(text("""
            INSERT INTO memory (id, project_id, kind, content, source, importance, pinned,
                                created_at, recall_count, valid_from_chapter)
            SELECT i::text, :pid, 'fact',
                CASE WHEN i = :size THEN 'Moonstone lighthouse'
                ELSE 'Harbor record ' || (i - (i % 10 = 0)::int)::text END,
                'author', 0.5, false, now(), 0, 0 FROM generate_series(1, :size) i
        """), params)
        s.execute(text("""
            INSERT INTO indexvector (id, project_id, generation_id, fingerprint, "values")
            SELECT min(id), project_id, :gid,
                encode(sha256(convert_to('["memory", "' || content || '"]', 'UTF8')), 'hex'),
                CASE WHEN content = 'Moonstone lighthouse' THEN '[1,0,0]' ELSE '[0,1,0]' END::json
            FROM memory WHERE project_id = :pid GROUP BY project_id, content
        """), params)
        s.commit()


@pytest.mark.parametrize("size", [32, 1000, 10000, 100000])
def test_authorized_scale(client, project, monkeypatch, size, record_property):
    seed(project["id"], size)
    monkeypatch.setattr(retrieval, "encode", lambda *a, **kw: [1.0, 0.0, 0.0])
    url = root(project)
    runs = int(os.getenv("NOVEL_OS_WARM_ACTIONS", "1"))
    assert runs >= 1
    for mode in ("lexical", "hybrid"):
        durations = []
        for i in range(runs + 1):
            start = time.perf_counter()
            result = search(client, url, "Moonstone", mode=mode, kind="memory")
            ms = round(1000 * (time.perf_counter() - start), 2)
            assert result["hits"][0]["text"] == "Moonstone lighthouse"
            assert not result["fallback"]
            if mode == "hybrid":
                assert result["coverage"]["memory"] == "ready"
            if i:
                durations.append(ms)
            else:
                record_property(mode + "_first_ms", ms)
        record_property(mode + "_warm_n", runs)
        record_property(mode + "_warm_ms", json.dumps(durations))
        record_property(mode + "_median_ms", statistics.median(durations))
        record_property(mode + "_p95_ms", sorted(durations)[math.ceil(.95 * runs) - 1])
        record_property(mode + "_max_ms", max(durations))
