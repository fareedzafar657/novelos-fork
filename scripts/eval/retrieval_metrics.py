"""Offline scoring of ordered evidence IDs. No storage, queries or provider calls."""

from collections import defaultdict
from math import ceil, isfinite, log2
from statistics import mean


def score(groups: list[dict[str, int]], packed: list[str], trace: dict, forbidden=()) -> dict:
    """One grade per eligible alternative, one credit per independent support group.

    Packed evidence is the actual bounded result, never padded with candidates.
    A missing group is attributed to the first stage where all its alternatives vanish.
    """
    membership = {}
    ideal = []
    for index, group in enumerate(groups):
        if not group:
            raise ValueError("Empty evidence group")
        for key, grade in group.items():
            if key in membership or type(grade) is not int or not 1 <= grade <= 3:
                raise ValueError("Expected distinct evidence IDs with grades 1 to 3")
            membership[key] = index, grade
        ideal.append(max(group.values()))

    blocked = set(forbidden)
    if blocked.intersection(membership):
        raise ValueError("Required evidence cannot be forbidden")
    result = {"length": len(packed), "leaks": sorted(blocked.intersection(packed)),
              "answered": bool(packed), "ambiguous": bool(trace.get("ambiguity"))}
    if not groups:
        return result

    credited = set()
    first = useful = 0
    dcg = 0.0
    for rank, key in enumerate(packed[:10], 1):
        if key not in membership:
            continue
        group_id, grade = membership[key]
        if group_id in credited:
            continue
        credited.add(group_id)
        first = first or rank
        useful += int(rank <= 5)
        dcg += (2 ** grade - 1) / log2(rank + 1)
    best = sum((2 ** grade - 1) / log2(rank + 1)
               for rank, grade in enumerate(sorted(ideal, reverse=True)[:10], 1))
    missing = []
    for group in groups:
        if group.keys().isdisjoint(packed):
            stage = next((name for name in ("eligible", "channels", "fused", "reranked")
                          if group.keys().isdisjoint(trace.get(name, ()) or ())), "packing")
            missing.append({"alternatives": sorted(group), "stage": stage})
    result.update(recall10=len(credited) / len(groups), precision5=useful / min(5, len(packed)) if packed else 0,
                  rr=1 / first if first else 0, ndcg10=dcg / best, complete=not missing, missing=missing)
    return result


def summarize(rows: list[dict]) -> dict:
    """Macro averages over answerable cases only. Latency includes all questions."""
    times = sorted(row["ms"] for row in rows)
    if any(not isfinite(t) or t < 0 for t in times):
        raise ValueError("Invalid latency")
    answerable = [row for row in rows if "recall10" in row]
    summary = {name: mean(row[name] for row in answerable) if answerable else None
               for name in ("recall10", "precision5", "rr", "ndcg10", "complete", "length")}
    summary["mrr"] = summary.pop("rr")
    summary.update(count=len(rows), excluded=len(rows) - len(answerable),
                   leaks=sum(len(row["leaks"]) for row in rows),
                   unsupported_hits=sum("recall10" not in row and row["answered"] for row in rows),
                   clarifications=sum(row["ambiguous"] for row in rows),
                   p95_ms=times[ceil(0.95 * len(times)) - 1] if times else None)
    return summary


def breakdown(rows: list[dict]) -> dict:
    """Keep order, fallback conditions and mode separate from the family averages."""
    partitions = defaultdict(list)
    for row in rows:
        partitions[row["phase"], row["mode"]].append(row)
    result = {}
    for (phase, mode), batch in partitions.items():
        families = defaultdict(list)
        for row in batch:
            families[row["family"]].append(row)
        result.setdefault(phase, {})[mode] = {
            "overall": summarize(batch),
            "families": {name: summarize(items) for name, items in families.items()},
        }
    return result
