"""Correlate exact search plans with sampled waits from the Docker diagnostic."""
import argparse
import json
from collections import Counter
from pathlib import Path


def scan_waits(plan, samples):
    # A plan notice arrives at completion. This is an approximate interval,
    # especially for short statements. Sampling can miss short waits.
    end = plan["end"]
    start = end - plan["ms"] / 1000
    counts = Counter()
    data_io = Counter()
    observations = 0
    for sample in samples:
        if start <= sample["ts"] <= end:
            observations += 1
            for pid, leader, kind, event in sample["activity"] or []:
                if pid == plan["pid"] and kind == "IO" and event in ("DataFileRead", "DataFileWrite"):
                    data_io[event] += 1
                if event and event.startswith("WAL"):
                    role = "other"
                    if pid == plan["pid"]:
                        role = "search"
                    elif leader == plan["pid"]:
                        role = "parallel"
                    counts[f"{role}/{kind}/{event}"] += 1
    return {"samples": observations, "wal_waits": dict(counts), "search_data_io": dict(data_io)}


def summarize(records, stats):
    if len(stats) < 3 or stats[0]["settings"].get("wal_io") != "on":
        raise ValueError("Missing WAL timing samples")
    samples = stats[1:]
    first, last = samples[0]["wal"], samples[-1]["wal"]
    if any(row["wal"]["reset"] != first["reset"] for row in samples):
        raise ValueError("WAL counters reset during diagnostic")
    delta = {key: last[key] - first[key] for key in first if key != "reset"}
    if min(delta.values()) < 0:
        raise ValueError("WAL counters decreased")
    scans = []
    for record in records:
        for plan in record.get("plans", []):
            if plan["phase"] != "nearest":
                continue
            if "pid" not in plan or "WAL Bytes" not in plan["plan"]:
                raise ValueError("Missing plan backend or WAL counters")
            scans.append({
                "session": record["session"], "started": record["started"],
                **{key: record[key] for key in ("step", "block", "pair", "policy") if key in record},
                "api_ms": record["ms"], "nearest_ms": plan["ms"],
                "plan_wal_bytes": plan["plan"]["WAL Bytes"],
                "read_ms": plan["plan"].get("I/O Read Time"),
                "write_ms": plan["plan"].get("I/O Write Time"),
                **scan_waits(plan, samples),
            })
    if not scans:
        raise ValueError("No recorded exact scans")
    if not any(scan["samples"] for scan in scans):
        raise ValueError("No activity samples overlap the recorded scans")
    return {"test_cluster_delta": delta, "scans": scans}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report", type=Path)
    path = parser.parse_args().report
    with path.open(encoding="utf8") as records, path.with_suffix(".stats.jsonl").open(encoding="utf8") as stats:
        print(json.dumps(summarize(map(json.loads, records), list(map(json.loads, stats))), indent=2))


if __name__ == "__main__":
    main()
