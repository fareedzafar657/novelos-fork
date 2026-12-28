"""Exercise offline validation without any database, model, or held-out search."""

import pytest

from scripts.eval import retrieval_accuracy
from scripts.eval.retrieval_accuracy import FROZEN, MODELS, paired, report, visible
from scripts.eval.retrieval_metrics import score


def test_compare_by_independent_family():
    rows = []
    for i, delta in enumerate([1, -1, 0]):
        rows.append({"family": i, "mode": "hybrid", "recall10": int(delta > 0)})
        rows.append({"family": i, "mode": "lexical", "recall10": int(delta < 0)})
    result = paired(rows)
    assert result["wins"] == result["ties"] == result["losses"] == 1
    assert result["mean_recall_delta"] == 0 and paired([]) == {}
    assert result == paired(rows)


def test_reject_incomplete_mixed_relabelled_and_out_of_scope(monkeypatch):
    corpus = {"a": {"body": "Example"}, "b": {"body": "Future", "start": 5}}
    q = {"id": "sample-2", "task": "example", "language": "en", "split": "development",
         "kind": "memory", "chapter": 4}
    key = {q["id"]: ["a"]}
    monkeypatch.setattr(retrieval_accuracy, "fixture", lambda: (corpus, [q], key))
    model = next(iter(MODELS))
    eligible = [k for k, doc in corpus.items() if visible(doc, q)]
    trace = {"eligible": eligible}
    packed = key[q["id"]]
    metrics = score([{k: 3} for k in packed], packed, trace)
    row = {
        **q,
        **metrics,
        "family": q["id"],
        "mode": "hybrid",
        "phase": "forward",
        "digest": MODELS[model][1],
        "model": model,
        "frozen": FROZEN,
        "trace": trace,
        "packed": packed,
    }
    with pytest.raises(ValueError, match="Incomplete"):
        report([row])
    with pytest.raises(ValueError, match="Duplicate"):
        report([row, row])
    with pytest.raises(ValueError, match="revision"):
        report([row, dict(row, digest="other")])
    with pytest.raises(ValueError, match="Scores"):
        report([dict(row, recall10=0)])
    with pytest.raises(ValueError, match="scope"):
        report([dict(row, packed=["unknown"])])
    with pytest.raises(ValueError, match="scope"):
        report([dict(row, trace=dict(trace, fused=["b"]))])
    with pytest.raises(ValueError, match="Invalid evidence pack"):
        report([dict(row, packed=["a", "a"])])
