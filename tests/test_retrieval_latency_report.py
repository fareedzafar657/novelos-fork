"""Validate the offline latency report independently from the Docker drill."""
from itertools import product

import pytest

from scripts.retrieval_latency import p95, summarize


def matrix():
    return [
        {"size": size, "load": load, "mode": mode, "session": session, "step": step,
             "ms": 10000 if not step else 300 if step % 2 else 10, "ok": True,
             "sql": {"nearest": 250} if mode == "hybrid" and step % 2 else {},
             "writes": int(load != "idle")}
        for size, load, mode, session, step in product(
            [32, 1000, 10000, 100000], ["idle", "ingest", "rebuild"],
            ["hybrid", "lexical"], range(3), range(35)
        )
    ]


def test_first_requests_and_repeats_reported_separately():
    assert p95(range(1, 103)) == 97
    results = summarize(matrix())
    assert len(results) == 24
    for record in results:
        assert record["first_ms"] == [10000] * 3
        assert record["n"] == 102
        assert record["median_ms"] == 155
        assert record["p95_ms"] == record["max_ms"] == record["changed_p95_ms"] == 300
        assert record["repeat_p95_ms"] == 10
        assert record["within_budget"] == (record["mode"] == "hybrid")
        assert record["nearest_scans"] == (51 if record["mode"] == "hybrid" else 0)
        assert record["overlapping_writes"] == (0 if record["load"] == "idle" else 102)


def test_keyword_report_requires_explicit_scope_and_complete_matrix():
    rows = [r for r in matrix() if r["mode"] == "lexical"]
    assert len(summarize(rows, lexical_only=True)) == 12
    with pytest.raises(ValueError):
        summarize(rows)
    with pytest.raises(ValueError):
        summarize(rows[:-1], lexical_only=True)


@pytest.mark.parametrize("width", [768, 1024])
def test_dense_report_keeps_width_native_scans_and_load_evidence(width):
    rows = [{**r, "dimension": width, "native_verified": True, "relation_bytes": 1024} for r in matrix()]
    assert {r["dimension"] for r in summarize(rows)} == {width}
    for change in ({"dimension": 3}, {"dimension": 512}, {"native_verified": False}, {"relation_bytes": 0}):
        with pytest.raises(ValueError):
            summarize([{**rows[0], **change}, *rows[1:]])
    with pytest.raises(ValueError, match="overlapping"):
        summarize({**r, "writes": 0} for r in rows)
    with pytest.raises(ValueError, match="scan"):
        summarize({**r, "sql": {}} for r in rows)


def test_incomplete_duplicate_failed_and_invalid_records_are_rejected():
    rows = matrix()
    for bad in [rows[:-1], rows + rows[:1], [*rows[1:], dict(rows[0], ok=False)],
                [*rows[1:], dict(rows[0], ms=float("nan"))]]:
        with pytest.raises(ValueError):
            summarize(bad)


def test_dense_cache_requires_a_prior_scan_of_the_same_query_in_each_session():
    rows = matrix()
    for row in rows:
        row.update(dimension=1024, native_verified=True, relation_bytes=1024)
        if row["mode"] == "hybrid":
            step = row["step"]
            row.update(query=("Moonstone", "lighthouse")[((step + 1) // 2) % 2],
                       nearest_cache_hit=step >= 2, sql={} if step >= 2 else {"nearest": 250})
    for result in summarize(reversed(rows)):
        if result["mode"] == "hybrid":
            assert result["nearest_cache_hits"] == 99
            assert result["nearest_scans"] == 3
    session = [r for r in rows if r["mode"] == "hybrid" and r["size"] == 1000 and r["session"] == 1]
    for step, patch in [(0, {"sql": {}, "nearest_cache_hit": True}),
                        (1, {"sql": {}, "nearest_cache_hit": True}),
                        (3, {"nearest_cache_hit": False}), (3, {"query": "unknown"}),
                        (3, {"sql": {"nearest": 50}})]:
        with pytest.raises(ValueError):
            summarize({**r, **patch} if r is session[step] else r for r in rows)
