"""Summarize one complete Docker latency run without opening a database."""
import argparse
import json
import math
from collections import defaultdict
from itertools import product
from pathlib import Path
from statistics import median

BUDGET_MS = {"lexical": 300, "hybrid": 2000}


def p95(samples):
    return sorted(samples)[math.ceil(0.95 * len(samples)) - 1]


def summarize(rows, *, lexical_only=False):
    groups = defaultdict(dict)
    dimensions = set()
    for row in rows:
        # Legacy latency packets used the three-coordinate stub. Never pool
        # those samples with a wide run, even when their step keys differ.
        width = row.get("dimension", 3)
        dimensions.add(width)
        if width not in (3, 768, 1024) or len(dimensions) != 1:
            raise ValueError("Mixed or unsupported vector dimensions")
        if width != 3:
            if row.get("native_verified") is not True or not row.get("relation_bytes"):
                raise ValueError("Missing native pgvector verification")
            if row["size"] >= 1000 and row["mode"] == "hybrid" and row["step"] % 2 and "nearest" not in row["sql"]:
                raise ValueError("Missing native scan for changed query")
        group = row["size"], row["load"], row["mode"]
        key = row["session"], row["step"]
        ms = row["ms"]
        if key in groups[group] or row["ok"] is not True or not math.isfinite(ms) or ms < 0:
            raise ValueError(f"Duplicate or invalid observation: {group} {key}")
        groups[group][key] = row
    modes = ("lexical",) if lexical_only else BUDGET_MS
    expected = set(product((32, 1000, 10000, 100000), ("idle", "ingest", "rebuild"), modes))
    steps = set(product(range(3), range(35)))
    if groups.keys() != expected or any(records.keys() != steps for records in groups.values()):
        raise ValueError("Incomplete latency matrix")

    dimension = dimensions.pop()
    results = []
    for (size, load, mode), records in sorted(groups.items()):
        first = [records[i, 0]["ms"] for i in range(3)]
        warm = [row for (_, step), row in records.items() if step]
        times = [r["ms"] for r in warm]
        limit = BUDGET_MS[mode]
        if dimension != 3 and load != "idle" and not any(r["writes"] for r in warm):
            raise ValueError("No overlapping writes in loaded condition")
        results.append({
            "size": size, "load": load, "mode": mode, "first_ms": first, "n": len(warm),
            "dimension": dimension, "relation_bytes": records[0, 0].get("relation_bytes"),
            "median_ms": round(median(times), 2), "p95_ms": p95(times), "max_ms": max(times),
            "budget_ms": limit, "within_budget": p95(times) < limit,
            "over_or_at_budget": sum(ms >= limit for ms in times),
            "changed_p95_ms": p95([r["ms"] for r in warm if r["step"] % 2]),
            "repeat_p95_ms": p95([r["ms"] for r in warm if not r["step"] % 2]),
            "overlapping_writes": sum(r["writes"] > 0 for r in warm),
            "nearest_scans": sum("nearest" in r["sql"] for r in warm),
        })
    return results


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    parser.add_argument("--lexical-only", action="store_true", help="Require the full keyword-only matrix")
    args = parser.parse_args()
    with args.report.open(encoding="utf8") as stream:
        rows = (json.loads(line) for line in stream)
        print(json.dumps(summarize(rows, lexical_only=args.lexical_only), indent=2))


if __name__ == "__main__":
    main()
