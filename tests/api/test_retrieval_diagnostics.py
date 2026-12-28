import json
from concurrent.futures import ThreadPoolExecutor

import pytest
from retrieval_contention import BatchGate, ScanPause, parse_counters
from retrieval_diagnostics import plan_record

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
        "Plan": {"Node Type": "Limit", "Plans": [
            {"Node Type": "Seq Scan", "Filter": "sensitive", "Actual Rows": 123, "Shared Read Blocks": 44},
        ]},
    }
    entry = plan_record("duration: 20.100 ms  plan:\n" + json.dumps(plan))
    assert entry["phase"] == "nearest" and entry["ms"] == 20.1
    assert entry["plan"]["Plans"][0]["Shared Read Blocks"] == 44
    assert "sensitive" not in json.dumps(entry)
    assert plan_record("other notice") is None
    plan["Query Text"] = "DELETE FROM indexvector"
    assert plan_record("duration: 40 ms  plan:\n" + json.dumps(plan)) is None


def test_coverage_probe_timing_is_classified():
    for statement in (pg_candidates._PRESENT, pg_candidates._HAS_VECTORS, pg_candidates._PRESENT_FALLBACK):
        plan = {"Query Text": statement.text, "Plan": {"Node Type": "Result"}}
        assert plan_record("duration: 7 ms  plan:\n" + json.dumps(plan))["phase"] == "present"
