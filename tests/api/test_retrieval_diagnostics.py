import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from retrieval_contention import BatchGate, ScanPause, parse_counters
from retrieval_diagnostics import plan_record

from scripts.retrieval_wal import scan_waits, summarize
from server.services import pg_candidates


def test_container_totals_include_all_devices_and_only_some_pressure():
    raw = """8:32 rbytes=0 wbytes=400 rios=2
8:48 wbytes=800 rbytes=16 dios=0
usage_usec 90
user_usec 10
some avg10=0.03 avg60=1.21 avg300=1.92 total=45
full avg10=0.00 avg60=0.50 avg300=1.00 total=23
cpu_some avg10=0.00 avg60=0.50 avg300=1.00 total=51"""
    assert parse_counters(raw) == {
        "rbytes": 16, "wbytes": 1200, "cpu_us": 90, "io_stall_us": 45, "cpu_stall_us": 51,
    }
    with pytest.raises(ValueError, match="cgroup"):
        parse_counters("usage_usec 90")


def test_adaptive_comparison_records_only_real_waits():
    outcomes = iter((None, True, False))
    pause = ScanPause(lambda: next(outcomes))
    pause.checkpoint()
    pause.enabled.set()
    for _ in range(3):
        pause.checkpoint()
    assert [released for _, released in pause.waits] == [True, False]


def test_worker_parks_until_resumed():
    gate = BatchGate()
    gate.checkpoint()
    with ThreadPoolExecutor(max_workers=1) as pool:
        gate.enabled.clear()
        job = pool.submit(gate.checkpoint)
        try:
            assert gate.parked.wait(5)
            gate.pause()
            assert not job.done()
        finally:
            gate.enabled.set()
        job.result(timeout=5)
        assert not gate.parked.is_set()


def test_plan_keeps_execution_counters_without_text_or_predicates():
    plan = {
        "Query Text": "WITH grouped AS (SELECT * FROM indexvector WHERE id='sensitive')",
        "Plan": {"Node Type": "Limit", "WAL Bytes": 17, "Plans": [
            {"Node Type": "Seq Scan", "Filter": "sensitive", "Actual Rows": 123, "Shared Read Blocks": 44},
        ]},
    }
    entry = plan_record("duration: 20.100 ms  plan:\n" + json.dumps(plan))
    assert entry["phase"] == "nearest" and entry["ms"] == 20.1
    assert entry["plan"]["Plans"][0]["Shared Read Blocks"] == 44
    assert entry["plan"]["WAL Bytes"] == 17
    assert "sensitive" not in json.dumps(entry)
    assert plan_record("other notice") is None
    plan["Query Text"] = "DELETE FROM indexvector"
    assert plan_record("duration: 40 ms  plan:\n" + json.dumps(plan)) is None


def test_wal_waits_separate_search_workers_and_other_sessions():
    plan = {"pid": 11, "end": 8, "ms": 500}
    active = [[11, None, "LWLock", "WALWrite"], [12, 11, "IO", "WALWrite"],
              [13, None, "IO", "WALSync"], [14, None, None, None], [15, 13, "IO", "DataFileRead"]]
    rows = [{"ts": t, "activity": active} for t in (7.49, 7.8, 8.01)]
    rows.append({"ts": 7.9, "activity": [[11, None, "IO", "DataFileWrite"]]})
    assert scan_waits(plan, rows) == {"samples": 2, "search_data_io": {"DataFileWrite": 1}, "wal_waits": {
        "search/LWLock/WALWrite": 1, "parallel/IO/WALWrite": 1, "other/IO/WALSync": 1,
    }}
    assert scan_waits(plan, []) == {"samples": 0, "wal_waits": {}, "search_data_io": {}}


def test_wal_report_keeps_cluster_totals_separate_and_rejects_reset():
    stats = [{"settings": {"wal_io": "on"}},
             {"ts": 1, "wal": {"reset": "same", "bytes": 11}, "activity": None},
             {"ts": 2, "wal": {"reset": "same", "bytes": 42}, "activity": None}]
    records = [{"session": 0, "started": 1, "ms": 1200, "pair": 7, "policy": "paused", "plans": [
        {"phase": "nearest", "pid": 1, "end": 2, "ms": 900, "plan": {"WAL Bytes": 0}},
    ]}]
    result = summarize(records, stats)
    assert result["test_cluster_delta"] == {"bytes": 31}
    assert result["scans"][0]["plan_wal_bytes"] == 0
    assert result["scans"][0]["pair"] == 7 and result["scans"][0]["policy"] == "paused"
    with pytest.raises(ValueError, match="overlap"):
        summarize(records, [stats[0], stats[1], {**stats[-1], "ts": 3}])
    with pytest.raises(ValueError, match="Missing plan"):
        summarize([{**records[0], "plans": [{"phase": "nearest"}]}], stats)
    stats[-1]["wal"]["reset"] = "new"
    with pytest.raises(ValueError, match="reset"):
        summarize(records, stats)


def test_coverage_probe_timing_is_classified():
    for statement in (pg_candidates._PRESENT, pg_candidates._HAS_VECTORS, pg_candidates._PRESENT_FALLBACK):
        plan = {"Query Text": statement.text, "Plan": {"Node Type": "Result"}}
        assert plan_record("duration: 7 ms  plan:\n" + json.dumps(plan))["phase"] == "present"
