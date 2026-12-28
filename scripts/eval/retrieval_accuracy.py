"""Summarize a complete, frozen retrieval drill offline without reopening a book."""

import argparse
import hashlib
import json
import random
from collections import Counter, defaultdict
from pathlib import Path
from statistics import mean

from .retrieval_metrics import score, summarize

MODELS = {
    "paraphrase-multilingual:278m": (768, "ba13c2e06707cde2895d11e3c6e7905685edcca25861b93ccf15f692256e4339"),
    "qwen3-embedding:0.6b": (1024, "ac6da0dfba84a81fdbfbaf330198c33cd77c4cdfc53e8bc50eb581914a15621d"),
}
MODES = ("exact", "lexical", "vector", "hybrid")
FROZEN = "dbbdf79d8d11c9e816e762081875c7b0dfad017cf179133dabf796fe421f0fb3"


def fixture():
    directory = Path(__file__).resolve().parents[2] / ".novelos-db" / "accuracy-v1"
    if not directory.is_dir():
        raise ValueError("Missing private accuracy-v1 fixture. See docs/HYBRID-SEARCH.md")
    data = [
        json.loads((directory / f"{part}.json").read_text(encoding="utf8")) for part in ("corpus", "questions", "key")
    ]
    if hashlib.sha256(json.dumps(data, sort_keys=True).encode()).hexdigest() != FROZEN:
        raise ValueError("Frozen corpus, questions or labels changed")
    return data


def visible(doc, case):
    if case["kind"] == "library":
        return "subject" in doc
    return (
        "subject" not in doc and not doc.get("private") and doc.get("start", 1) <= case["chapter"] < doc.get("end", 999)
    )


def paired(rows):
    """Resample whole answerable families. Never count a replay as another example."""
    lookup = {(r["family"], r["mode"]): r["recall10"] for r in rows if "recall10" in r}
    deltas = [value - lookup[family, "lexical"] for (family, mode), value in lookup.items() if mode == "hybrid"]
    if not deltas:
        return {}
    rng = random.Random(17)
    estimates = sorted(sum(rng.choices(deltas, k=len(deltas))) / len(deltas) for _ in range(2000))
    return {
        "families": len(deltas),
        "wins": sum(d > 0 for d in deltas),
        "ties": deltas.count(0),
        "losses": sum(d < 0 for d in deltas),
        "mean_recall_delta": mean(deltas),
        "bootstrap95": [estimates[49], estimates[1949]],
    }


def describe(batch):
    summary = summarize(batch)
    stages = Counter(miss["stage"] for r in batch for miss in r.get("missing", []))
    return {
        **summary,
        "missing_groups": dict(stages),
        "fallbacks": sum(r["fallback"] for r in batch),
        "top1": sum(r.get("rr") == 1 for r in batch),
        "complete_count": sum(r.get("complete", False) for r in batch),
        "empty_insufficient": sum(r["task"] == "insufficient" and not r["answered"] for r in batch),
    }


def report(rows):
    signatures = {(r["model"], r["digest"], r["frozen"]) for r in rows}
    if len(signatures) != 1:
        raise ValueError("Require one model revision and one frozen fixture")
    model, digest, frozen = signatures.pop()
    corpus, cases, key = fixture()
    if frozen != FROZEN or model not in MODELS or digest != MODELS[model][1]:
        raise ValueError("Unrecognized corpus or encoder revision")
    expected = {}
    for case in cases:
        phases = ["forward", "reverse"]
        if case["id"].endswith("-1"):
            phases.extend(["indexing", "revoked", "offline"])
        for phase in phases:
            for mode in MODES:
                expected[case["id"], phase, mode] = case
    buckets = defaultdict(list)
    baseline = {}
    for row in rows:
        family, phase, mode = row["family"], row["phase"], row["mode"]
        case = expected.pop((family, phase, mode), None)
        if not case or any(row[k] != case[k] for k in ("split", "task", "language")):
            raise ValueError("Duplicate or unexpected observation")
        eligible = {k for k, doc in corpus.items() if visible(doc, case)}
        trace = row["trace"]
        candidates = set(row["packed"])
        for stage in ("channels", "fused", "reranked"):
            candidates.update(trace.get(stage, ()))
        if set(trace["eligible"]) != eligible or not candidates <= eligible:
            raise ValueError("Evidence outside frozen scope")
        if len(row["packed"]) > 10 or len(set(row["packed"])) != len(row["packed"]):
            raise ValueError("Invalid evidence pack")
        metrics = score([{k: 3} for k in key[family]], row["packed"], trace, corpus.keys() - eligible)
        if any(row[k] != v for k, v in metrics.items()):
            raise ValueError("Scores differ from frozen labels")
        buckets[row["split"], phase].append(row)
        baseline[family, phase, mode] = row["packed"]
    if expected:
        raise ValueError("Incomplete retrieval drill")
    result = {"model": model, "digest": digest, "fixture": frozen, "observations": len(rows)}
    for (split, phase), batch in buckets.items():
        groups = defaultdict(list)
        for row in batch:
            for label in ("all", row["task"], row["language"]):
                groups[row["mode"], label].append(row)
        section = {"hybrid_vs_lexical": paired(batch)}
        for (mode, label), data in groups.items():
            section.setdefault(mode, {})[label] = describe(data)
        result.setdefault(split, {})[phase] = section
    result["order_changes"] = [
        [family, mode]
        for (family, phase, mode), hits in baseline.items()
        if phase == "forward" and hits != baseline[family, "reverse", mode]
    ]
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    path = parser.parse_args().report
    with path.open(encoding="utf8") as stream:
        print(json.dumps(report(list(map(json.loads, stream))), indent=2))


if __name__ == "__main__":
    main()
