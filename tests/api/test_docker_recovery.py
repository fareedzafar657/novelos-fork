"""Opt-in local Docker drill. Both databases and the media are disposable."""
import hashlib
import os
import re
import shutil
import subprocess
import time
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import inspect, text
from sqlalchemy.engine import make_url
from sqlmodel import Session
from test_dispatch_policy import GRANT, LIMIT, configure
from test_hybrid_search import PROFILE
from test_publish import _png, _upload
from test_release_policy import approve, link, ok, publish, setup, source, submit

from scripts.docker_db import client_env, compose
from server import db
from server.main import create_app
from server.models import IndexGeneration, IndexVector
from server.services import dispatch_policy

pytestmark = pytest.mark.skipif(os.getenv("NOVEL_OS_DOCKER_DRILL") != "1", reason="explicit Docker drill only")


def admin(*args, **kw):
    return compose("exec", "-T", "test", args[0], "-U", "postgres", *args[1:], **kw)


def inventory(schema):
    """Hash complete rows, retaining duplicates, independent of physical order."""
    result = {}
    with db.engine().connect() as conn:
        assert conn.scalar(text("select current_schema()")) == schema
        assert conn.scalar(text("select '[1,0]'::public.vector OPERATOR(public.<=>) '[1,0]'::public.vector")) == 0
        for name in inspect(conn).get_table_names(schema=schema):
            table = conn.dialect.identifier_preparer.quote(name)
            rows = conn.execute(text(f"select row_to_json(t)::text from {table} t order by 1"))
            digest = hashlib.sha256()
            for row in rows.scalars():
                digest.update(row.encode() + b"\n")
            result[name] = digest.hexdigest()
    return result


def test_independent_restore(isolated_database, tmp_path, monkeypatch, record_property, caplog):
    schema = isolated_database
    assert schema and re.fullmatch("novelos_test_[0-9a-f]{12}", schema)
    url = make_url(os.environ["NOVEL_OS_DATABASE_URL"])
    base = make_url(client_env("test")["NOVEL_OS_DATABASE_URL"])
    assert url.set(query={}) == base and url.query == {"options": f"-c search_path={schema}"}
    assert compose("port", "test", "5432", stdout=subprocess.PIPE, text=True).stdout.strip() == "127.0.0.1:55434"
    assert Path(os.environ["NOVEL_OS_DATA_DIR"]) == tmp_path
    monkeypatch.setenv("NOVEL_OS_LOCAL_ONLY", "0")
    monkeypatch.setenv("NOVEL_OS_LLM", "fake")
    monkeypatch.delenv("NOVEL_OS_PASSWORD", raising=False)
    db.reset_engine()
    marker = "withdrawn-" + uuid.uuid4().hex
    with TestClient(create_app()) as c:
        review, library = setup(c)
        receipt = source(c, library, "Synthetic atlas")
        claim = submit(c, review, receipt)
        approve(c, review, claim)
        evidence = link(c, "Synthetic book", publish(c, review))
        pid = evidence.split("/")[3]
        root = "/api/projects/" + pid
        ok(c.post(root + "/chapters", json={"text": "A map."}))
        history = root + "/chapters/1/versions"
        ok(c.post(history, json={}))
        ok(c.patch(root + "/chapters/1", json={"text": "The map."}))
        versions = ok(c.get(history))
        ok(c.post(root + "/memory", json={"kind": "decision", "content": marker, "pinned": True}))
        image = ok(_upload(c, pid, _png()))[0]
        configure(c, pid, [GRANT], [LIMIT])
        query = {"query": "Arch", "mode": "lexical", "kind": "library"}
        previous = ok(c.post(root + "/retrieval/search", json=query))["hits"]
        assert previous and "East Arch" in str(previous)
        configure(c, pid, [], revision=1)
        private = ok(c.post(root + "/manuscript-review/run", json={"trigger": "manual"}))
    # pg_dump stores the portable source. The restored server must regenerate
    # the same native value, included in the complete row digests below.
    with Session(db.engine()) as s:
        generation = IndexGeneration(project_id=pid, kind="memory", profile=PROFILE, status="inactive")
        s.add(generation)
        s.flush()
        s.add(IndexVector(project_id=pid, generation_id=generation.id,
                          fingerprint="restore-probe", values=[0.6, 0.8, 0]))
        s.commit()
        assert s.scalar(text("SELECT embedding::text FROM indexvector WHERE fingerprint='restore-probe'")) == "[0.6,0.8,0]"
    before = inventory(schema)
    db.reset_engine()
    media = Path("media", pid, image["sha256"] + ".png")
    backup = tmp_path / "snapshot"
    (backup / media).parent.mkdir(parents=True)
    shutil.copyfile(tmp_path / media, backup / media)
    assert hashlib.sha256((backup / media).read_bytes()).hexdigest() == image["sha256"]
    archive = backup / "good.dump"
    with archive.open("xb") as out:
        admin("pg_dump", "-Fc", "-n", schema, "-d", base.database, stdout=out)
    good = hashlib.sha256(archive.read_bytes()).digest()
    partial = archive.with_suffix(".partial")
    partial.write_bytes(archive.read_bytes()[:-2048])
    # The source history and media must not help the restored application.
    with db.engine().begin() as conn:
        assert conn.execute(text("delete from chapterversion")).rowcount == len(versions)
    (tmp_path / media).unlink()
    db.reset_engine()
    scratch = "novel_restore_" + uuid.uuid4().hex
    started = time.monotonic()
    admin("createdb", "-T", "template0", scratch)
    try:
        admin("psql", "-X", "-v", "ON_ERROR_STOP=1", "-d", scratch, "-c", "create extension vector")
        with pytest.raises(subprocess.CalledProcessError), partial.open("rb") as stream:
            admin("pg_restore", "--single-transaction", "--exit-on-error", "-d", scratch,
                  stdin=stream, stderr=subprocess.PIPE)
        check = admin("psql", "-X", "-d", scratch, "-Atqc", f"select to_regnamespace('{schema}') is null",
                      stdout=subprocess.PIPE, text=True)
        assert check.stdout.strip() == "t"
        assert hashlib.sha256(archive.read_bytes()).digest() == good
        with archive.open("rb") as stream:
            admin("pg_restore", "--single-transaction", "--exit-on-error", "-d", scratch, stdin=stream)
        target = tmp_path / "restored"
        (target / media).parent.mkdir(parents=True)
        shutil.copyfile(backup / media, target / media)
        assert hashlib.sha256((target / media).read_bytes()).hexdigest() == image["sha256"]
        monkeypatch.setenv("NOVEL_OS_DATABASE_URL", url.set(database=scratch).render_as_string(hide_password=False))
        monkeypatch.setenv("NOVEL_OS_DATA_DIR", str(target))
        assert inventory(schema) == before
        record_property("tables", len(before))
        with TestClient(create_app()) as restored:
            assert ok(restored.get(history)) == versions
            assert restored.get(image["url"]).content == _png()
            assert ok(restored.get(root + "/manuscript-review"))["report"] == private
            assert ok(restored.post(root + "/retrieval/search", json=query))["hits"] == previous
            assert marker in str(ok(restored.get(root + "/memory")))
            with pytest.raises(dispatch_policy.Denied), dispatch_policy.attempt("openai", "text", project=pid):
                pytest.fail("Revoked route permitted after restore")
            ok(restored.post(library + "/" + receipt + "/remove"))
            assert "East Arch" not in str(ok(restored.post(root + "/retrieval/search", json=query)))
            assert marker not in caplog.text
            record_property("restore_seconds", round(time.monotonic() - started, 3))
    finally:
        db.reset_engine()
        admin("dropdb", scratch)
