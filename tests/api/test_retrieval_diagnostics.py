import json

from retrieval_diagnostics import plan_record

from server.services import pg_candidates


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
