"""On-demand studio setup. No installation, provider login, network probe or migration."""

import importlib.util
import os
import platform
import shutil
from time import perf_counter

import psutil
import sqlalchemy as sa
from alembic.script import ScriptDirectory
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel, ConfigDict
from sqlmodel import col

from core.llm_client import find_cli

from ..config import settings
from ..db import _alembic_config, engine
from ..models import Chapter, Connection, Project
from ..services import backup_policy, migration_preview, provider_capabilities


def private(response: Response):
    response.headers["Cache-Control"] = "no-store"


router = APIRouter(prefix="/setup", tags=["setup"], dependencies=[Depends(private)])


@router.get("")
def inspect_workspace() -> dict:
    data = settings().data_dir
    head = ScriptDirectory.from_config(_alembic_config()).get_current_head()
    db = engine()
    info: dict = {"database": db.dialect.name, "head": head, "connected": False,
                  "vector": False, "providers": [], "cli": [
                      name for name, binary in provider_capabilities.CLI.items() if find_cli(binary)],
                  "system": platform.system(), "cores": os.cpu_count(),
                  "memory_gib": round(psutil.virtual_memory().total / 2**30, 1),
                  "docker_cli": bool(shutil.which("docker")),
                  "psycopg": importlib.util.find_spec("psycopg") is not None,
                  "storage_mb": shutil.disk_usage(data).free // 2**20,
                  "writable": os.access(data, os.W_OK), "backup": backup_policy.status()}
    try:
        with db.connect() as conn:
            start = perf_counter()
            conn.exec_driver_sql("SELECT 1")
            info.update(connected=True, latency_ms=round((perf_counter() - start) * 1000, 2),
                        revision=conn.scalar(sa.text("SELECT version_num FROM alembic_version")),
                        books=conn.scalar(sa.select(sa.func.count()).select_from(Project)),
                        chapters=conn.scalar(sa.select(sa.func.count()).select_from(Chapter)),
                        providers=sorted(conn.scalars(sa.select(col(Connection.provider)))))
            if db.dialect.name == "postgresql":
                info["vector"] = migration_preview._probe_vector(conn)
    except (sa.exc.SQLAlchemyError, migration_preview.PreviewError):
        info["diagnostic"] = "Check the database URL, migration revision and public vector extension."
    return info


class Archive(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str


def _run(name: str | None = None) -> dict:
    try:
        return backup_policy.run(name)
    except backup_policy.BackupError as exc:
        raise HTTPException(409, str(exc)) from exc


@router.post("/backup")
def backup():
    return _run()


@router.post("/preview")
def preview(body: Archive):
    return _run(body.name)
