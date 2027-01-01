"""Inventory a closed SQLite snapshot and optionally rehearse in a throwaway PG schema.

No application engine, startup hook, credentials from the book or cutover path.
The target must already have the vector extension installed by its administrator.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import secrets
import sqlite3
import time
import uuid
from pathlib import Path
from typing import Any

import sqlalchemy as sa
from alembic import command
from alembic.script import ScriptDirectory
from sqlalchemy.engine import Connection
from sqlmodel import SQLModel

from server.db import _alembic_config
from server.importer.backup import EPHEMERAL, EPHEMERAL_REFS, EXPORT_OMITTED, TABLE_CLASSES
from server.publish.media import TYPE_EXT


class PreviewError(ValueError):
    """Safe to display without including connection strings or manuscript data."""


def _snapshot(path: Path) -> sa.Engine:
    path = path.resolve(strict=True)
    if not path.is_file() or any(Path(str(path) + suffix).exists() for suffix in ("-wal", "-journal", "-shm")):
        raise PreviewError("Use a closed, consistent SQLite backup without journal files.")

    def connect() -> sqlite3.Connection:
        db = sqlite3.connect(path.as_uri() + "?mode=ro&immutable=1", uri=True)
        db.execute("PRAGMA query_only=ON")
        return db

    return sa.create_engine("sqlite://", creator=connect, hide_parameters=True)


def _files(source: Connection, root: Path) -> list[dict[str, str]]:
    """Only inspect referenced files inside the supplied snapshot's media tree."""
    files = []
    root = root.resolve()
    for table in ("media", "audiotrack"):
        t = SQLModel.metadata.tables[table]
        for row in source.execute(sa.select(t).order_by(t.c.id)).mappings():
            if table == "media":
                ext = TYPE_EXT.get(row["content_type"], "bin")
                relative = Path(row["project_id"]) / f"{row['sha256']}.{ext}"
            else:
                # The old absolute path may refer to a live workspace. Never open it.
                name = Path(row["path"].replace("\\", "/")).name
                relative = Path(row["project_id"]) / "audio" / name
            path = (root / relative).resolve()
            if not path.is_relative_to(root) or relative.anchor or ".." in relative.parts:
                raise PreviewError("Unsafe media path in snapshot.")
            status = "missing"
            if path.is_file():
                status = "ok" if path.stat().st_size == row["size"] else "size mismatch"
                if table == "media":
                    digest = hashlib.sha256()
                    with path.open("rb") as stream:
                        for block in iter(lambda: stream.read(1024 * 1024), b""):
                            digest.update(block)
                    if digest.hexdigest() != row["sha256"]:
                        status = "checksum mismatch"
            files.append({"table": table, "id": row["id"], "relative_path": relative.as_posix(), "status": status})
    return files


def _inventory(source: Connection, media: Path) -> dict[str, Any]:
    tables = set(sa.inspect(source).get_table_names())
    if not {"project", "chapter", "alembic_version"} <= tables:
        raise PreviewError("Expected a versioned NovelOS SQLite snapshot.")
    revision = source.scalar(sa.text("SELECT version_num FROM alembic_version"))
    head = ScriptDirectory.from_config(_alembic_config()).get_current_head()
    counts = {t.name: source.scalar(sa.select(sa.func.count()).select_from(t))
              for t in SQLModel.metadata.sorted_tables if t.name in tables}
    warnings = []
    if counts.get("memory") or counts.get("codexentry"):
        warnings.append("Keep memories and Codex entries project-scoped. Review ownership before sharing.")
    if counts.get("connection"):
        warnings.append("Reauthorize credentials separately. Stored keys are excluded.")
    if counts.get("betareader"):
        warnings.append("Reader tokens are replaced in the rehearsal.")
    blockers = []
    if not counts["project"] and not (counts.get("universe") and counts.get("universerelease")):
        blockers.append("Empty workspace. Verify the snapshot identity.")
    if revision != head or tables != set(TABLE_CLASSES) | {"alembic_version"}:
        blockers.append("Schema differs from this build. Upgrade a separate copy and review extra tables first.")
    if source.exec_driver_sql("PRAGMA foreign_key_check").first():
        blockers.append("Broken foreign key references.")
    if source.exec_driver_sql("PRAGMA quick_check").scalar() != "ok":
        blockers.append("SQLite integrity check failed.")
    if not blockers:
        # A foreign key can resolve to a valid row in the wrong book.
        for table in SQLModel.metadata.sorted_tables:
            for fk in table.foreign_keys:
                parent = fk.column.table
                if "project_id" not in table.c or "project_id" not in parent.c:
                    continue
                pair = table.join(parent, fk.parent == fk.column)
                mismatch = sa.select(table.c.id).select_from(pair).where(
                    table.c.project_id != parent.c.project_id
                ).limit(1)
                if source.execute(mismatch).first():
                    blockers.append(f"Cross-project reference in {table.name}.{fk.parent.name}.")
    files = [] if blockers else _files(source, media)
    if any(f["status"] != "ok" for f in files):
        blockers.append("Missing or inconsistent media. Verify the snapshot media root.")
    return {
        "revision": revision, "head": head, "counts": counts, "files": files,
        "excluded_tables": sorted(name for name, kind in TABLE_CLASSES.items() if kind == EPHEMERAL),
        "warnings": warnings, "blockers": blockers,
        "rollback": "Rehearsal always rolls back. After any future live writes, reconcile changes before reverting.",
    }


def _probe_vector(target: Connection) -> str:
    version = target.scalar(sa.text(
        "SELECT extversion FROM pg_extension WHERE extname = 'vector' AND extnamespace = 'public'::regnamespace"
    ))
    if not version:
        raise PreviewError("Install the vector extension in public on the disposable target first.")
    # The closest vector belongs to another project. Filter before taking top-1.
    closest = target.scalar(sa.text("""
        WITH candidates(project_id, label, embedding) AS (VALUES
            ('other', 'hidden', CAST('[1,0,0]' AS public.vector(3))),
            ('mine', 'far', CAST('[0,1,0]' AS public.vector(3))),
            ('mine', 'near', CAST('[1,0.1,0]' AS public.vector(3))))
        SELECT label FROM candidates WHERE project_id = :project
        ORDER BY embedding OPERATOR(public.<=>) CAST(:query AS public.vector(3)) LIMIT 1
    """), {"project": "mine", "query": "[1,0,0]"})
    if closest != "near":
        raise PreviewError("Filtered cosine lookup failed.")
    return str(version)


def _copy_and_compare(source: Connection, target: Connection) -> dict[str, int]:
    """Compare durable rows in primary-key order without logging their contents."""
    verified = {}
    for table in SQLModel.metadata.sorted_tables:
        name = table.name
        if TABLE_CLASSES[name] == EPHEMERAL:
            continue
        columns = [c for c in table.columns if c.name not in EXPORT_OMITTED.get(name, set())]
        query = sa.select(*columns).order_by(*table.primary_key.columns)
        expected = hashlib.sha256()
        count = 0
        # Bound memory when copying managed source files.
        size = 1 if name == "sourceasset" else 250
        stream = query.execution_options(yield_per=size) if name == "sourceasset" else query
        for batch in source.execute(stream).mappings().partitions(size):
            rows = []
            for item in batch:
                row = dict(item)
                for owner, key in EPHEMERAL_REFS:
                    if owner == name:
                        row[key] = None
                if name == "audiotrack":
                    row["path"] = Path(row["path"].replace("\\", "/")).name
                expected.update(json.dumps(row, sort_keys=True, default=str).encode())
                if name == "betareader":
                    row["token"] = secrets.token_urlsafe(24)
                elif name == "connection":
                    row["api_key"] = ""
                rows.append(row)
            target.execute(table.insert(), rows)
            count += len(rows)
        actual = hashlib.sha256()
        seen = 0
        for record in target.execute(query.execution_options(yield_per=size)).mappings():
            actual.update(json.dumps(dict(record), sort_keys=True, default=str).encode())
            seen += 1
        if count != seen or actual.digest() != expected.digest():
            raise PreviewError(f"Count or content mismatch in {name}.")
        verified[name] = seen
    return verified


def _rehearse(source: Connection, url: str) -> dict[str, Any]:
    dest = sa.engine.make_url(url)
    if (dest.drivername != "postgresql+psycopg" or dest.host not in {"127.0.0.1", "localhost", "::1"}
            or dest.database not in {"novel_os_rehearsal", "novel_os_test"} or dest.query):
        raise PreviewError("Use a dedicated loopback novel_os_rehearsal or novel_os_test database with psycopg.")
    engine = sa.create_engine(dest, hide_parameters=True)
    schema = "novelos_trial_" + uuid.uuid4().hex
    try:
        with engine.connect() as target:
            tx = target.begin()
            try:
                if target.scalar(sa.text("SELECT current_database()")) != dest.database:
                    raise PreviewError("Connected database differs from the requested rehearsal target.")
                target.exec_driver_sql("SET LOCAL TIME ZONE 'UTC'")
                started = time.perf_counter()
                version = _probe_vector(target)
                vector_ms = (time.perf_counter() - started) * 1000
                target.execute(sa.schema.CreateSchema(schema))
                target.execute(sa.text("SELECT set_config('search_path', :schema, true)"), {"schema": schema})
                if target.scalar(sa.text("SELECT current_schema()")) != schema:
                    raise PreviewError("Cannot isolate target schema.")
                cfg = _alembic_config()
                cfg.attributes["connection"] = target
                command.upgrade(cfg, "head")
                verified = _copy_and_compare(source, target)
            finally:
                tx.rollback()
            if sa.inspect(target).has_schema(schema):
                raise PreviewError("Rehearsal schema survived rollback.")
            return {"vector_version": version, "verified_rows": verified, "rolled_back": True,
                    "vector_probe_ms": round(vector_ms, 2),
                    "rehearsal_ms": round((time.perf_counter() - started) * 1000, 2)}
    finally:
        engine.dispose()


def preview(snapshot: Path, media: Path, *, rehearsal_url: str | None = None) -> dict[str, Any]:
    engine = _snapshot(snapshot)
    try:
        with engine.connect() as source:
            report = _inventory(source, media)
            if rehearsal_url is not None and not report["blockers"]:
                report["rehearsal"] = _rehearse(source, rehearsal_url)
            return report
    finally:
        engine.dispose()


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("snapshot", type=Path, help="Closed SQLite backup, never a running workspace")
    parser.add_argument("--media", type=Path, required=True, help="Matching backup media directory")
    parser.add_argument("--rehearse", action="store_true", help="Use NOVEL_OS_REHEARSAL_URL and roll back")
    args = parser.parse_args()
    url = os.environ.get("NOVEL_OS_REHEARSAL_URL") if args.rehearse else None
    if args.rehearse and not url:
        parser.error("Set NOVEL_OS_REHEARSAL_URL explicitly.")
    try:
        report = preview(args.snapshot, args.media, rehearsal_url=url)
    except PreviewError as error:
        parser.error(str(error))
    except (sa.exc.SQLAlchemyError, OSError, ValueError):
        parser.error("Preview failed. Check snapshot, file access, target permissions and schema compatibility.")
    print(json.dumps(report, indent=2))
    return 1 if report["blockers"] else 0


if __name__ == "__main__":
    raise SystemExit(main())
