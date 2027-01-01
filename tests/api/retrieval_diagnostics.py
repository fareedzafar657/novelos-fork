"""Opt-in diagnostics for the disposable indexing drill. Never persist SQL or bind values."""
import json
import time
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from threading import Event

from sqlalchemy import event, text

_FIELDS = {
    "Node Type", "Relation Name", "Index Name", "Join Type", "Plan Rows", "Actual Rows", "Actual Loops",
    "Rows Removed by Filter", "Hash Batches", "Sort Method", "Sort Space Type", "Sort Space Used",
    "Shared Hit Blocks", "Shared Read Blocks", "Shared Written Blocks", "Shared Dirtied Blocks",
    "Temp Read Blocks", "Temp Written Blocks", "I/O Read Time", "I/O Write Time",
    "Temp I/O Read Time", "Temp I/O Write Time", "Workers Launched", "Peak Memory Usage",
    "WAL Records", "WAL FPI", "WAL Bytes",
}


def compact(node):
    result = {k: v for k, v in node.items() if k in _FIELDS}
    if "Plans" in node:
        result["Plans"] = [compact(child) for child in node["Plans"]]
    return result


def plan_record(message):
    if " ms  plan:" not in message:
        return None
    prefix, body = message.split(" ms  plan:", 1)
    plan = json.loads(body)
    sql = plan["Query Text"].strip()
    if sql.startswith(("WITH grouped AS", "WITH winners AS")) and "indexvector" in sql:
        phase = "nearest"
    elif sql.startswith("SELECT EXISTS") and ("FROM indexvector" in sql or "JOIN indexvector" in sql):
        phase = "present"
    elif sql.startswith("SELECT m.id, m.content, m.kind, m.chapter"):
        phase = "candidates"
    else:
        return None
    return {"phase": phase, "ms": float(prefix.split()[-1]), "plan": compact(plan["Plan"])}


_SAMPLE = text("""
    SELECT clock_timestamp() AS sampled, blks_read, blks_hit, temp_bytes, blk_read_time, blk_write_time,
           (SELECT json_agg(json_build_array(relname, n_live_tup, n_dead_tup, n_mod_since_analyze,
                        last_autoanalyze, last_autovacuum, last_analyze))
              FROM pg_stat_user_tables WHERE schemaname = current_schema()
               AND relname IN ('memory','indexvector')) AS relations,
           (SELECT json_agg(phase) FROM pg_stat_progress_vacuum WHERE datname = current_database()) AS vacuum,
           (SELECT json_agg(phase) FROM pg_stat_progress_analyze WHERE datname = current_database()) AS analyze,
           (SELECT json_agg(json_build_array(pid, leader_pid, wait_event_type, wait_event))
              FROM pg_stat_activity WHERE datname = current_database()
                AND state = 'active' AND pid <> pg_backend_pid()) AS activity,
           (SELECT json_build_object('bytes', wal_bytes, 'fpi', wal_fpi, 'full', wal_buffers_full,
                    'writes', wal_write, 'syncs', wal_sync, 'write_ms', wal_write_time,
                    'sync_ms', wal_sync_time, 'reset', stats_reset) FROM pg_stat_wal) AS wal,
           (SELECT json_build_array(checkpoints_timed, checkpoints_req, buffers_checkpoint,
                    buffers_backend, buffers_backend_fsync, stats_reset) FROM pg_stat_bgwriter) AS checkpoints
      FROM pg_stat_database WHERE datname = current_database()
""")


@contextmanager
def profile(db, report, analyze):
    """Observe real executions once. A separate autocommit connection avoids stale statistics."""
    plans = []
    errors = []
    stop = Event()

    def attach(conn, record):
        def notice(diag):
            try:
                entry = plan_record(diag.message_primary)
                if entry:
                    plans.append({"end": time.time(), "pid": conn.info.backend_pid, **entry})
            except (ValueError, TypeError, KeyError, IndexError):
                errors.append("Invalid plan notice")
        conn.add_notice_handler(notice)

    def monitor():
        with db.connect().execution_options(isolation_level="AUTOCOMMIT") as conn, (
            report.with_suffix(".stats.jsonl").open("x", encoding="utf8")
        ) as out:
            settings = conn.execute(text("""
                SELECT current_setting('block_size') AS block_size, current_setting('shared_buffers') AS buffers,
                       current_setting('track_wal_io_timing') AS wal_io,
                       current_setting('synchronous_commit') AS synchronous_commit,
                       current_setting('fsync') AS fsync,
                       current_setting('track_io_timing') AS io, current_setting('autovacuum') AS autovacuum,
                       current_setting('auto_explain.log_min_duration') AS threshold
            """)).mappings().one()
            assert settings["io"] == settings["wal_io"] == "on" and settings["threshold"] == "5ms"
            print(json.dumps({"settings": dict(settings), "analyze_first": analyze}), file=out)
            while True:
                sample = dict(conn.execute(_SAMPLE).mappings().one())
                sample["waits"] = [row[3] for row in sample["activity"] or []] or None
                print(json.dumps({"ts": time.time(), **sample}, default=str), file=out, flush=True)
                if stop.wait(0.10):
                    break

    with ThreadPoolExecutor(max_workers=1) as pool:
        observer = pool.submit(monitor)
        event.listen(db, "connect", attach)
        try:
            if analyze:
                with db.begin() as conn:
                    conn.exec_driver_sql("ANALYZE memory, indexvector, indexgeneration")
            yield plans
        finally:
            stop.set()
            observer.result()
            event.remove(db, "connect", attach)
        assert not errors
