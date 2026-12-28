"""Prove the stored projection can be added and removed without rebuilding an index."""
import os

import pytest
from alembic import command
from sqlalchemy import text
from sqlmodel import Session, select
from test_hybrid_search import PROFILE
from test_retrieval_scale import seed

from server import db
from server.models import IndexGeneration, IndexVector
from server.services import pg_candidates, retrieval

PRE_NATIVE = "ad607abbce30"
NATIVE = "cb4e61a07df2"


def test_portable_storage(client):
    with Session(db.engine()) as s:
        if s.get_bind().dialect.name == "sqlite":
            assert "embedding" not in s.execute(text("PRAGMA table_xinfo(indexvector)")).scalars(1).all()
        else:
            enabled = s.scalar(text("SELECT to_regtype('public.vector') IS NOT NULL"))
            assert pg_candidates.has_native(s) == enabled


@pytest.mark.skipif(os.getenv("NOVEL_OS_TEST_PGVECTOR") != "1", reason="requires pgvector")
def test_native_upgrade_ranking_and_rollback(client, project, isolated_database, monkeypatch):
    assert isolated_database.startswith("novelos_test_")
    cfg = db._alembic_config()
    command.downgrade(cfg, PRE_NATIVE)
    pid = project["id"]
    seed(pid, 1100)
    monkeypatch.setattr(retrieval, "encode", lambda *args, **kwargs: [1.0, 0.0, 0.0])
    with Session(db.engine()) as s:
        # Preserve double precision in the portable source even when the
        # search representation rounds to float32.
        s.execute(text("""UPDATE indexvector SET "values" = '[0.123456789123,0.9,0]' WHERE id='1'"""))
        other = IndexGeneration(project_id=pid, kind="memory", profile={**PROFILE, "dimension": 2})
        s.add(other)
        s.flush()
        s.add(IndexVector(project_id=pid, generation_id=other.id, fingerprint="other", values=[1, 0]))
        s.commit()

    def compare(native):
        with Session(db.engine()) as s:
            assert pg_candidates.has_native(s) is native
            rows = s.execute(text('SELECT id, "values"::text FROM indexvector ORDER BY id')).all()
            generation = s.exec(select(IndexGeneration).where(IndexGeneration.status == "active")).one()
            allowed = set(s.exec(select(IndexVector.fingerprint).where(IndexVector.generation_id == generation.id)))
            scores = retrieval.exact(s, generation, allowed, [1.0, 0.0, 0.0])
            assert len(scores) == 120
            q = retrieval.Query(query="Moonstone", kind="memory")
            result = retrieval.search(s, pid, q)
            assert result["coverage"]["memory"] == "ready" and not result["fallback"]
            assert result == retrieval.search(s, pid, q, trace={})
            return rows, list(scores.items()), result

    expected = compare(False)
    with db.engine().connect() as conn:
        with conn.begin() as tx:
            cfg.attributes["connection"] = conn
            command.upgrade(cfg, NATIVE)
            assert conn.scalar(text("SELECT count(embedding) FROM indexvector")) == len(expected[0])
            tx.rollback()
        del cfg.attributes["connection"]
    assert compare(False) == expected
    command.upgrade(cfg, NATIVE)
    assert compare(True) == expected
    with Session(db.engine()) as s:
        dims = s.execute(text("SELECT DISTINCT public.vector_dims(embedding) FROM indexvector")).scalars()
        assert set(dims) == {2, 3}
        assert s.scalar(text("""
            UPDATE indexvector SET "values" = '[0,0,1]' WHERE id='1' RETURNING embedding::text
        """)) == "[0,0,1]"
        s.rollback()
    command.downgrade(cfg, PRE_NATIVE)
    assert compare(False) == expected
    command.upgrade(cfg, "head")
    assert compare(True) == expected


@pytest.mark.skipif(os.getenv("NOVEL_OS_TEST_PGVECTOR") != "1", reason="requires pgvector")
def test_storage_policy_preserves_wide_vectors_and_downgrades(client, project, isolated_database):
    assert isolated_database.startswith("novelos_test_")
    cfg = db._alembic_config()
    policy = text("""
        SELECT attstorage, reloptions FROM pg_attribute JOIN pg_class ON attrelid = pg_class.oid
        WHERE attrelid = 'indexvector'::regclass AND attname = 'embedding'
    """)
    with Session(db.engine()) as s:
        storage, options = s.execute(policy).one()
        assert storage == "m" and "toast_tuple_target=4600" in options
        pid = project["id"]
        generation = IndexGeneration(project_id=pid, kind="memory", profile={**PROFILE, "dimension": 3072})
        s.add(generation)
        s.flush()
        s.add(IndexVector(project_id=pid, generation_id=generation.id, fingerprint="wide",
                          values=[i / 3072 for i in range(3072)]))
        s.commit()
    command.downgrade(cfg, NATIVE)
    with Session(db.engine()) as s:
        storage, options = s.execute(policy).one()
        assert storage == "e" and not options
        assert not s.scalar(text("SELECT to_regclass('retrievalrevision')"))
        assert s.scalar(text("SELECT public.vector_dims(embedding) FROM indexvector")) == 3072
    command.upgrade(cfg, "head")
    with Session(db.engine()) as s:
        assert s.scalar(text("SELECT embedding OPERATOR(public.=) \"values\"::text::public.vector FROM indexvector"))
