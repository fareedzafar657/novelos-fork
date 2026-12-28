"""Paired exact-search drill for the disposable Docker diagnostics database."""

import json
import subprocess
import time
from threading import Event

from scripts.docker_db import compose


class BatchGate:
    """Park the staging iterator after commit and delay, outside the transaction."""

    def __init__(self):
        self.enabled = Event()
        self.enabled.set()
        self.parked = Event()

    def checkpoint(self):
        if not self.enabled.is_set():
            self.parked.set()
            try:
                if not self.enabled.wait(180):
                    raise TimeoutError("Staging worker did not resume")
            finally:
                self.parked.clear()

    def pause(self):
        self.enabled.clear()
        assert self.parked.wait(60), "No staging boundary reached"


def counters():
    # Read only the test service's Linux cgroup. No samples inside timed searches.
    data = compose(
        "exec",
        "-T",
        "test",
        "sh",
        "-c",
        "cd /sys/fs/cgroup && cat io.stat && cat cpu.stat && cat io.pressure",
        stdout=subprocess.PIPE,
        text=True,
    ).stdout
    return parse_counters(data)


def parse_counters(data):
    totals = {"rbytes": 0, "wbytes": 0}
    for line in data.splitlines():
        fields = line.split()
        if not fields:
            continue
        if ":" in fields[0]:
            for field in fields[1:]:
                key, _, value = field.partition("=")
                if key in ("rbytes", "wbytes"):
                    totals[key] += int(value)
        elif fields[0] == "usage_usec":
            totals["cpu_us"] = int(fields[1])
        elif fields[0] == "some":
            totals["io_stall_us"] = int(fields[-1].split("=")[1])
    if len(totals) != 4 or not any("rbytes=" in line for line in data.splitlines()):
        raise ValueError("Missing test container cgroup v2 I/O or CPU counters")
    return totals


def paired_searches(run, gate, committed, ready, worker, lookup, phases, plans, out):
    # Alternate order across blocks and sessions. Revisit the same nine distinct
    # vectors in order so a one-entry shortlist cannot satisfy the second pass.
    for block in range(4):
        results = {}
        for active in (bool((block + run) % 2), not (block + run) % 2):
            if active:
                ready.clear()
                gate.enabled.set()
                assert ready.wait(60)
            else:
                gate.pause()
            before = counters()
            offset = len(committed)
            start = time.time()
            for i in range(9):
                key = block * 9 + i
                phases.clear()
                plans.clear()
                started = time.time()
                tick = time.perf_counter()
                result = lookup(key)
                ms = round(1000 * (time.perf_counter() - tick), 2)
                assert not worker.done()
                assert "nearest" in phases and any(p["phase"] == "nearest" for p in plans)
                assert result["coverage"]["memory"] == "ready" and not result["fallback"]
                assert result["hits"][0]["text"] == "Moonstone lighthouse"
                assert results.setdefault(key, result["hits"]) == result["hits"]
                print(
                    json.dumps(
                        {
                            "session": run,
                            "block": block,
                            "active": active,
                            "pair": key,
                            "started": started,
                            "ms": ms,
                            "sql": phases,
                            "plans": plans,
                        }
                    ),
                    file=out,
                    flush=True,
                )
            end = time.time()
            rows = sum(committed[offset:])
            assert (rows > 0) == active
            after = counters()
            delta = {k: after[k] - before[k] for k in before}
            assert min(delta.values()) >= 0
            print(
                json.dumps(
                    {
                        "session": run,
                        "block": block,
                        "active": active,
                        "rows": rows,
                        "start": start,
                        "end": end,
                        "counters": delta,
                    }
                ),
                file=out,
                flush=True,
            )
