"""Bounded encrypted recovery rehearsals. No caller-selected paths or live cutover."""

import argparse
import io
import os
import re
import shutil
import tempfile
import threading
import uuid
import zipfile
from datetime import datetime, timezone
from pathlib import Path

import sqlalchemy as sa
from alembic.script import ScriptDirectory
from cryptography.fernet import Fernet, InvalidToken
from sqlmodel import SQLModel

from ..config import settings
from ..db import _alembic_config, engine
from . import migration_preview as migration

LIMIT = 64 * 1024 * 1024
NAME = re.compile(r"\d{8}T\d{6}Z-[a-f0-9]{32}\.nosbackup")
LOCK = threading.Lock()


class BackupError(ValueError):
    pass


def _cipher() -> Fernet:
    try:
        return Fernet(os.environ.get("NOVEL_OS_BACKUP_KEY", "").encode())
    except ValueError as exc:
        raise BackupError("Configure a valid NOVEL_OS_BACKUP_KEY and keep a separate copy.") from exc


def _queue() -> Path:
    return settings().data_dir / ".workspace-backup-pending"


def _destination() -> Path | None:
    value = os.environ.get("NOVEL_OS_BACKUP_DIR", "").strip()
    if not value:
        return None
    root = Path(value)
    data = settings().data_dir
    if not root.is_absolute() or "://" in value or root.resolve().is_relative_to(data):
        raise BackupError("Choose an absolute mounted folder outside workspace data.")
    return root.resolve()


def status() -> dict:
    info: dict = {"configured": False, "queued": _queue().exists(), "archives": [], "ready": False,
                  "cloud": False, "same_volume": None, "free_mb": None}
    try:
        root = _destination()
        if root is None:
            return dict(info, message="Set NOVEL_OS_BACKUP_DIR to a separate mounted destination.")
        _cipher()
        info["configured"] = True
        # A missing mount must never silently redirect writes to the underlying disk.
        if not (root / ".novelos-target").is_file() or (root / ".novelos-target").is_symlink():
            return dict(info, message="Reconnect the destination and check its .novelos-target marker.")
        free = shutil.disk_usage(root).free
        info.update(same_volume=root.stat().st_dev == settings().data_dir.stat().st_dev,
                    free_mb=free // 2**20,
                    archives=sorted((p.name for p in root.iterdir() if NAME.fullmatch(p.name)
                                     and not p.is_symlink() and p.is_file()), reverse=True))
        if not os.access(root, os.W_OK) or free < LIMIT * 2:
            return dict(info, message="Check destination permissions and free at least 128 MiB.")
        return dict(info, ready=True, message="Destination available.")
    except BackupError as exc:
        return dict(info, message=str(exc))
    except OSError:
        return dict(info, message="Destination unavailable. Check the mount and permissions.")


def _database(path: Path) -> None:
    """Read one consistent transaction and verify durable rows using the T03 copier."""
    db = sa.create_engine(sa.URL.create("sqlite", database=str(path)), hide_parameters=True)
    try:
        with engine().connect() as source, db.begin() as target:
            if source.dialect.name == "postgresql":
                source.exec_driver_sql("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            elif source.dialect.name == "sqlite":
                source.exec_driver_sql("BEGIN")
            else:
                raise BackupError("Use SQLite or PostgreSQL for workspace rehearsal.")
            head = ScriptDirectory.from_config(_alembic_config()).get_current_head()
            if source.scalar(sa.text("SELECT version_num FROM alembic_version")) != head:
                raise BackupError("Schema mismatch. Rehearse the upgrade on a copy first.")
            if source.scalar(sa.text("SELECT count(*) FROM run WHERE status IN ('queued','running')")):
                raise BackupError("Wait for active runs to finish before backing up.")
            target.exec_driver_sql("PRAGMA max_page_count=16384")
            SQLModel.metadata.create_all(target)
            target.exec_driver_sql("CREATE TABLE alembic_version (version_num VARCHAR(32) PRIMARY KEY)")
            target.execute(sa.text("INSERT INTO alembic_version VALUES (:head)"), {"head": head})
            migration._copy_and_compare(source, target)
            tables = SQLModel.metadata.tables
            target.execute(tables["dispatchconfig"].delete())
            target.execute(tables["agent"].update().values(autonomy="ask", grants={}))
            target.execute(tables["projectaccess"].update().values(rules={}, scenes={}))
            target.execute(tables["betaround"].update().values(status="closed"))
    finally:
        db.dispose()


def _files() -> dict[Path, tuple[int, int]]:
    data = settings().data_dir
    files = {}
    for root in (data / "media", data / "recycle"):
        for path in (root, *root.rglob("*")):
            if path.is_symlink() or path.resolve() != path:
                raise BackupError("Remove linked media paths before rehearsal.")
            if path.is_file():
                st = path.stat()
                files[path] = (st.st_size, st.st_mtime_ns)
    return files


def _pack(cipher: Fernet) -> bytes:
    files = _files()
    with tempfile.TemporaryDirectory() as tmp:
        db = Path(tmp) / "novel_os.db"
        _database(db)
        if db.stat().st_size + sum(size for size, _ in files.values()) > LIMIT:
            raise BackupError("Workspace exceeds the 64 MiB rehearsal limit. Use an offline backup.")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as archive:
            archive.write(db, db.name)
            for path in files:
                archive.write(path, path.relative_to(settings().data_dir).as_posix())
        if files != _files():
            raise BackupError("Files changed during backup. Retry with editing paused.")
        return cipher.encrypt(buf.getvalue())


def _verify(path: Path, cipher: Fernet, output: Path | None = None) -> dict:
    if path.is_symlink() or path.stat().st_size > LIMIT * 2:
        raise BackupError("Invalid workspace archive.")
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        with zipfile.ZipFile(io.BytesIO(cipher.decrypt(path.read_bytes()))) as archive:
            if sum(i.file_size for i in archive.infolist()) > LIMIT:
                raise BackupError("Archive exceeds the rehearsal limit.")
            for item in archive.infolist():
                name = item.filename
                if ((name != "novel_os.db" and not name.startswith(("media/", "recycle/")))
                        or any(part in ("", ".", "..") for part in name.split("/"))
                        or "\\" in name or ":" in name):
                    raise BackupError("Unexpected archive member.")
                dest = root / name
                dest.parent.mkdir(exist_ok=True, parents=True)
                with dest.open("xb") as out, archive.open(item) as stream:
                    shutil.copyfileobj(stream, out)
        report = migration.preview(root / "novel_os.db", root / "media")
        if report["blockers"]:
            raise BackupError("Restore check failed. Verify book count, schema, links and media.")
        if output is not None:
            # Offline inspection only. Refuse any existing folder, including empty ones.
            output.mkdir(mode=0o700)
            shutil.copytree(root, output, dirs_exist_ok=True)
        counts = report["counts"]
        return {"books": counts["project"], "chapters": counts["chapter"],
                "versions": counts["chapterversion"], "files": len(archive.infolist()) - 1,
                "revision": report["revision"], "status": "verified"}


def run(name: str | None = None) -> dict:
    if not LOCK.acquire(blocking=False):
        raise BackupError("A workspace verification is already running.")
    try:
        cipher = _cipher()
        try:
            root = _destination()
        except OSError:
            if name is not None:
                raise
            _queue().touch(exist_ok=True)
            return {"status": "queued", "message": "Check destination availability."}
        if root is None:
            raise BackupError("Configure an external destination first.")
        health = status()
        if name is None and not health["ready"]:
            _queue().touch(exist_ok=True)
            return {"status": "queued", "message": health["message"]}
        if name is not None:
            if not NAME.fullmatch(name) or name not in health["archives"]:
                raise BackupError("Archive unavailable. Refresh the list.")
            return _verify(root / name, cipher)
        # A crash while copying rows or media must leave a visible retry request.
        _queue().touch(exist_ok=True)
        payload = _pack(cipher)
        health = status()
        if not health["ready"] or _destination() != root:
            return {"status": "queued", "message": "Recheck the backup destination and free space."}
        stem = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ-") + uuid.uuid4().hex
        final = root / (stem + ".nosbackup")
        pending = None
        try:
            with tempfile.NamedTemporaryFile(dir=root, delete=False) as out:
                pending = Path(out.name)
                out.write(payload)
                out.flush()
                os.fsync(out.fileno())
            result = _verify(pending, cipher)
            pending.rename(final)
        finally:
            if pending is not None:
                pending.unlink(missing_ok=True)
        _queue().unlink(missing_ok=True)
        return dict(result, archive=final.name)
    except (InvalidToken, zipfile.BadZipFile, migration.PreviewError, sa.exc.SQLAlchemyError) as exc:
        raise BackupError("Verification failed. Check the archive, encryption key and database integrity.") from exc
    except OSError as exc:
        raise BackupError("Storage unavailable. Check free space and permissions before retrying.") from exc
    finally:
        LOCK.release()


def main() -> None:
    parser = argparse.ArgumentParser(description="Check an encrypted workspace archive offline.")
    parser.add_argument("archive", type=Path)
    parser.add_argument("--extract", type=Path, help="New private directory for isolated inspection only")
    args = parser.parse_args()
    try:
        report = _verify(args.archive, _cipher(), args.extract)
    except (OSError, ValueError, InvalidToken, zipfile.BadZipFile, sa.exc.SQLAlchemyError):
        parser.error("Recovery failed. Check key, integrity, permissions and that the output does not exist.")
    print(report)


if __name__ == "__main__":
    main()
