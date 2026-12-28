"""T03 rehearsal on synthetic data only. No default application database or provider."""

import hashlib
import json
import os
import sqlite3
from contextlib import closing
from datetime import datetime

import pytest
import sqlalchemy as sa
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.migration import MigrationContext
from sqlmodel import Session, SQLModel

from server import db
from server.models import Agent, BetaReader, BetaRound, Chapter, ChapterVersion, Connection, Media, Memory, Project
from server.services import migration_preview as migration

PRE_CACHE = "6723c98ce85b"
ART = b"synthetic cover"
SHA = hashlib.sha256(ART).hexdigest()


def _seed(conn):
    with Session(conn) as session:
        session.add(Project(id="book", title="Winter", bible={"names": ["雪", "Mira"]}))
        session.flush()
        session.add(BetaRound(id="round", project_id="book", name="Preview", chapters=[1]))
        session.flush()
        # Seed the actual historical schema, before revision and rich history columns.
        def insert_existing(row):
            table = sa.Table(row.__tablename__, sa.MetaData(), autoload_with=conn, resolve_fks=False)
            session.execute(table.insert().values(**row.model_dump(include=set(table.c.keys()))))

        insert_existing(Agent(id="author", project_id="book", role="scribe", name="Wren"))
        insert_existing(Chapter(id="first", project_id="book", number=1, assigned_agent_id="author",
                            text="Mira saw 雪.", doc={"type": "doc", "content": []},
                            updated_at=datetime(2025, 12, 1, 19, 10, 2)))
        session.flush()
        insert_existing(ChapterVersion(chapter_id="first", text="Early frost."))
        session.add_all([
            Memory(project_id="book", kind="decision", content="Private ruling", pinned=True),
            Connection(provider="ollama", api_key="private-key", default_model="local-model"),
            BetaReader(round_id="round", name="Ada", token="private-token"),
            Media(id="art", project_id="book", content_type="image/png", sha256=SHA, size=len(ART)),
        ])
        session.commit()


@pytest.fixture
def snapshot(tmp_path):
    path = tmp_path / "closed copy.db"
    media = tmp_path / "media"
    (media / "book").mkdir(parents=True)
    (media / "book" / f"{SHA}.png").write_bytes(ART)
    engine = sa.create_engine(sa.URL.create("sqlite", database=str(path)))
    try:
        with engine.begin() as conn:
            cfg = db._alembic_config()
            cfg.attributes["connection"] = conn
            command.upgrade(cfg, "head")
            _seed(conn)
    finally:
        engine.dispose()
    return path, media


def test_preview_is_read_only_and_does_not_select_an_implicit_target(snapshot, monkeypatch):
    path, media = snapshot
    original = path.read_bytes()
    monkeypatch.setenv("NOVEL_OS_REHEARSAL_URL", "invalid")
    monkeypatch.setattr(db, "engine", lambda: pytest.fail("Application database accessed"))
    report = migration.preview(path, media)
    assert not report["blockers"] and "rehearsal" not in report
    assert report["counts"]["chapterversion"] == report["counts"]["project"] == 1
    assert report["files"] == [{"table": "media", "id": "art", "relative_path": f"book/{SHA}.png", "status": "ok"}]
    assert any("ownership" in message for message in report["warnings"])
    assert all(value not in json.dumps(report) for value in ("private-key", "private-token", "Private ruling"))
    assert path.read_bytes() == original
    assert not list(path.parent.glob("*.db-*"))
    with pytest.raises(FileNotFoundError):
        migration.preview(path.with_name("missing.db"), media)
    assert not path.with_name("missing.db").exists()


def test_unsafe_target_or_inconsistent_snapshot_cannot_start_transfer(snapshot):
    path, media = snapshot
    with pytest.raises(migration.PreviewError, match="dedicated"):
        migration.preview(path, media, rehearsal_url="postgresql+psycopg://localhost/production")
    (media / "book" / f"{SHA}.png").write_bytes(b"wrong")
    report = migration.preview(path, media, rehearsal_url="invalid")
    assert report["blockers"] and report["files"][0]["status"] == "checksum mismatch"
    assert "rehearsal" not in report
    path.with_name(path.name + "-wal").touch()
    with pytest.raises(migration.PreviewError, match="closed"):
        migration.preview(path, media)


@pytest.mark.parametrize(("statement", "reason"), [
    ("UPDATE alembic_version SET version_num='6723c98ce85b'", "Schema differs"),
    ("UPDATE chapter SET assigned_agent_id='missing'", "Broken foreign key"),
    ("UPDATE agent SET project_id='other'", "Cross-project reference"),
])
def test_preview_blocks_incompatible_snapshots_before_connecting(snapshot, statement, reason):
    path, media = snapshot
    with closing(sqlite3.connect(path)) as conn:
        conn.execute("PRAGMA foreign_keys=OFF")
        conn.execute("INSERT INTO project (id, title, author, genre, premise, bible, target_words, status, "
                     "created_at, updated_at) VALUES ('other', 'Other', '', '', '', '{}', 1, 'drafting', "
                     "'2025-01-01', '2025-01-01')")
        conn.execute(statement)
        conn.commit()
    report = migration.preview(path, media, rehearsal_url="invalid")
    assert any(reason in blocker for blocker in report["blockers"])
    assert "rehearsal" not in report


def test_missing_media_never_falls_back_to_the_application_directory(snapshot):
    path, media = snapshot
    other_root = media.with_name("missing-media")
    report = migration.preview(path, other_root, rehearsal_url="invalid")
    assert report["files"][0]["status"] == "missing"
    assert report["blockers"] and not other_root.exists()


def test_populated_upgrade_rollback_and_retry(isolated_database):
    db.reset_engine()
    try:
        cfg = db._alembic_config()
        with db.engine().begin() as conn:
            cfg.attributes["connection"] = conn
            command.upgrade(cfg, PRE_CACHE)
            _seed(conn)

        def check_book():
            with Session(db.engine()) as session:
                chapter = session.execute(sa.select(Chapter.text, Chapter.doc, Chapter.updated_at,
                                                    Chapter.assigned_agent_id).where(Chapter.id == "first")).one()
                assert chapter.text == "Mira saw 雪." and chapter.doc == {"type": "doc", "content": []}
                assert chapter.updated_at == datetime(2025, 12, 1, 19, 10, 2)
                assert session.scalar(sa.select(Agent.name).where(Agent.id == chapter.assigned_agent_id)) == "Wren"
                assert session.scalar(sa.select(ChapterVersion.text)) == "Early frost."
                assert session.get(Project, "book").bible["names"] == ["雪", "Mira"]
                assert session.scalar(sa.select(Connection.api_key)) == "private-key"

        for attempt in range(2):
            db.init_db()
            check_book()
            with db.engine().begin() as conn:
                ctx = MigrationContext.configure(conn, opts={"include_object": db.include_schema_object})
                assert compare_metadata(ctx, SQLModel.metadata) == []
                if attempt == 0:
                    cfg.attributes["connection"] = conn
                    command.downgrade(cfg, PRE_CACHE)
                    assert "continuityscan" not in sa.inspect(conn).get_table_names()
            check_book()
    finally:
        db.reset_engine()


@pytest.mark.skipif(os.getenv("NOVEL_OS_TEST_PGVECTOR") != "1", reason="requires disposable pgvector database")
def test_real_pgvector_rehearsal_and_interrupted_rollback(snapshot, monkeypatch):
    url = os.environ["NOVEL_OS_TEST_DATABASE_URL"]
    path, media = snapshot
    before = path.read_bytes()
    report = migration.preview(path, media, rehearsal_url=url)
    result = report["rehearsal"]
    assert result["vector_version"] and result["rolled_back"]
    assert result["rehearsal_ms"] >= result["vector_probe_ms"] >= 0
    for table in ("project", "chapter", "chapterversion", "memory", "betareader", "connection", "media"):
        assert result["verified_rows"][table] == 1

    copy = migration._copy_and_compare
    schemas = []

    def interrupt(source, target):
        schemas.append(target.scalar(sa.text("SELECT current_schema()")))
        copy(source, target)
        assert target.scalar(sa.select(Connection.api_key)) == ""
        assert target.scalar(sa.select(Connection.default_model)) == "local-model"
        assert target.scalar(sa.select(BetaReader.token)) != "private-token"
        assert target.scalar(sa.select(Chapter.text)) == "Mira saw 雪."
        raise RuntimeError("interrupted after copy")

    with monkeypatch.context() as patch:
        patch.setattr(migration, "_copy_and_compare", interrupt)
        with pytest.raises(RuntimeError, match="interrupted after copy"):
            migration.preview(path, media, rehearsal_url=url)
    engine = sa.create_engine(url)
    try:
        with engine.connect() as conn:
            assert not sa.inspect(conn).has_schema(schemas[0])
            assert migration._probe_vector(conn) == result["vector_version"]
    finally:
        engine.dispose()
    assert path.read_bytes() == before
