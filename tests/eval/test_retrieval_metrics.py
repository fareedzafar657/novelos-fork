"""Independent scoring checks. Never call a provider or open a workspace."""
import math

import pytest

from scripts.eval.retrieval_metrics import breakdown, score, summarize
from server.services.retrieval import Document, Query, rank


def test_equivalents_do_not_inflate_independent_support():
    groups = [{"a": 3, "copy": 3}, {"b": 2}, {"date": 1}]
    row = score(groups, ["noise", "a", "copy", "b"], {"eligible": ["date"]})
    assert row["recall10"] == 2 / 3 and row["precision5"] == 2 / 4
    assert row["rr"] == 0.5 and not row["complete"]
    assert row["missing"] == [{"alternatives": ["date"], "stage": "channels"}]
    assert row["ndcg10"] == pytest.approx((7 / math.log2(3) + 3 / math.log2(5)) /
                                        (7 + 3 / math.log2(3) + 1 / math.log2(4)))


def test_rank_depth_and_pack_coverage_differ():
    row = score([{"last": 3}], [str(i) for i in range(10)] + ["last"], {})
    assert row["complete"]
    assert row["rr"] == row["recall10"] == row["ndcg10"] == row["precision5"] == 0


def test_diagnostics_do_not_change_packing():
    docs = [Document("a", "memory", "first " * 25, "fact"), Document("b", "memory", "second", "fact")]
    query = Query(query="first", mode="hybrid", budget=100)
    trace = {'ambiguity': ['stale']}
    scores = {"a": 1, "b": 0.2}
    hits = rank(docs, query, scores, trace=trace)
    assert "ambiguity" not in trace
    assert hits == rank(docs, query, scores)
    assert trace["channels"]["a"] == {"lexical": 1, "vector": 1}
    assert trace["fused"] == trace["reranked"] == ["a", "b"]
    assert [hit["id"] for hit in hits] == ["b"]
    row = score([{"a": 3}], ["b"], trace)
    assert row["missing"][0]["stage"] == "packing"


def test_hybrid_keeps_both_channel_leaders_through_shortlisting_and_packing():
    # Each noisy document has two votes, enough to displace both single
    # channel leaders even before the byte budget is applied.
    docs = [Document(f"noise-{i:03}", "memory", f"stone record {i}", "fact") for i in range(95)]
    docs.extend([Document("word", "memory", "stone", "fact"),
                 Document("meaning", "memory", "岩石", "fact")])
    scores = {doc.key: 0.1 for doc in docs[:-2]}
    scores["meaning"] = 0.95
    q = Query(query="stone", mode="hybrid", limit=3, budget=100)
    trace = {}
    hits = rank(docs, q, scores, trace=trace)
    assert len(trace["fused"]) == 80
    assert {h["id"] for h in hits} == {"noise-000", "word", "meaning"}
    assert hits[0]["id"] == "noise-000"  # strongest agreement still wins
    assert hits == rank(docs[::-1], q, scores)
    assert all(h["id"] != "word" for h in rank(docs, q.model_copy(update={"mode": "vector"}), scores))
    assert all(h["id"] != "meaning" for h in rank(docs, q.model_copy(update={"mode": "lexical"}), scores))


def test_empty_answers_exclusions_and_disclosures():
    rows = [dict(score([{"gold": 2}], [], {}), ms=4),
            dict(score([], ["private"], {}, ["private"]), ms=2),
            dict(score([], [], {"ambiguity": ["North", "South"]}), ms=5)]
    summary = summarize(rows)
    assert summary["count"] == 3 and summary["excluded"] == 2
    assert summary["leaks"] == summary["clarifications"] == summary["unsupported_hits"] == 1
    assert summary["p95_ms"] == 5
    assert summary["precision5"] == summary["mrr"] == 0
    assert summarize(rows[1:])["ndcg10"] is None
    assert summarize([])["p95_ms"] is None


@pytest.mark.parametrize("groups", [[{}], [{"a": 4}], [{"a": 1}, {"a": 2}], [{"private": 1}]])
def test_inconsistent_key_rejected(groups):
    with pytest.raises(ValueError):
        score(groups, [], {}, ["private"])


def test_mode_and_order_stay_separate():
    row = dict(score([{"key": 3}], ["key"], {}), family="alias", phase="forward", mode="hybrid", ms=3)
    report = breakdown([row, dict(row, phase="reverse", ms=7), dict(row, mode="lexical", ms=1)])
    assert report["forward"]["hybrid"]["families"]["alias"]["p95_ms"] == 3
    assert report["reverse"]["hybrid"]["overall"]["p95_ms"] == 7
    assert report["forward"]["lexical"]["overall"]["p95_ms"] == 1
