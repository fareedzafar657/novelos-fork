"""Staging checkpoints, pressure signals and cross-connection writer exclusion."""
import os
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from sqlalchemy import text
from sqlalchemy.engine import Connection
from sqlmodel import Session
from test_hybrid_search import add, build, command, indexed, status  # noqa: F401

from server.db import engine
from server.models import IndexGeneration, Memory
from server.services import index_jobs, index_pacing, retrieval


def test_copy_pause_releases_after_last_reader_even_on_error(monkeypatch):
    assert index_pacing.pause_for_search() is None
    entered = Event()
    wait_for = index_pacing._guard.wait_for

    def observe(predicate, timeout):
        assert timeout == 0.5
        entered.set()
        return wait_for(predicate, timeout=5)

    monkeypatch.setattr(index_pacing._guard, "wait_for", observe)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with index_pacing.scanning():
            with pytest.raises(RuntimeError, match="failed query"), index_pacing.scanning():
                waiting = pool.submit(index_pacing.pause_for_search)
                assert entered.wait(5)
                raise RuntimeError("failed query")
            assert not waiting.done()
        assert waiting.result(timeout=5) is True
    assert index_pacing.pause_for_search() is None


def test_copy_pause_times_out_under_continuous_search():
    with index_pacing.scanning():
        assert index_pacing.pause_for_search() is False
        assert index_pacing.limits(1024) == (4, 0.100)


def test_pause_between_reuse_batches(monkeypatch):
    calls = []
    monkeypatch.setattr(index_pacing, "pause_for_search", lambda: calls.append(True))
    reuse = {str(i) for i in range(33)}
    batches = index_jobs.staging_batches(reuse | {"new"}, {"old"}, reuse, 1024)
    assert next(batches)[0] == "delete"
    assert next(batches)[0] == "copy"
    assert not calls
    assert next(batches)[0] == "copy"
    assert calls == [True]
    assert [action for action, _, _ in batches] == ["encode"]
    assert calls == [True]


def test_stale_vector_cleanup_yields_to_search_without_delaying_encoding(monkeypatch):
    calls = []
    monkeypatch.setattr(index_pacing, "pause_for_search", lambda: calls.append(True))
    stale = {str(i) for i in range(65)}
    batches = list(index_jobs.staging_batches({"new", "more"}, stale, set(), 1024))
    assert [len(batch) for action, batch, _ in batches if action == "delete"] == [32, 32, 1]
    assert [action for action, _, _ in batches[-2:]] == ["encode", "encode"]
    assert len(calls) == 2


def test_dynamic_batches_and_reader_cleanup():
    keys = {str(i) for i in range(73)}
    batches = index_jobs.staging_batches(keys | {"new"}, {"obsolete"}, keys, 1024)
    assert next(batches)[:2] == ("delete", ["obsolete"])
    first = next(batches)
    assert len(first[1]) == 32
    with index_pacing.scanning():
        with pytest.raises(RuntimeError), index_pacing.scanning():
            raise RuntimeError("failed scan")
        second = next(batches)
        assert len(second[1]) == 4 and second[2] > first[2]
    remaining = list(batches)
    assert len(remaining[0][1]) == 32 and remaining[-1][:2] == ("encode", ["new"])
    assert sorted(k for _, batch, _ in [first, second, *remaining[:-1]] for k in batch) == sorted(keys)
    assert index_pacing.limits(8192)[0] == 4


def test_reuse_pause_and_resume(client, project, indexed, monkeypatch):  # noqa: F811
    url, tick = indexed
    pid = project["id"]
    with Session(engine()) as s:
        s.add_all(Memory(project_id=pid, kind="fact", content=f"Courier {n}") for n in range(35))
        s.commit()
    total = build(client, url)["total"]
    tick()
    add(client, url, "A freshly added orchard.")
    candidate = build(client, url)
    original = index_jobs.staging_batches
    seen = []

    def interrupt(*args):
        for action, batch, delay in original(*args):
            yield action, batch, delay
            if not seen:
                seen.extend(batch)
                command(client, url, candidate["id"], "pause")

    with monkeypatch.context() as patch:
        patch.setattr(index_jobs, "staging_batches", interrupt)
        tick()
    paused = status(client, url)[0]
    assert paused["status"] == "paused"
    assert paused["done"] == paused["reused"] == len(seen) == 32
    command(client, url, candidate["id"], "resume")
    stage = index_jobs.stage_batch
    binds = []

    def inspect_stage(bind, *args):
        binds.append(bind)
        result = stage(bind, *args)
        if isinstance(bind, Connection):
            assert not bind.in_transaction()
        return result

    with monkeypatch.context() as patch:
        patch.setattr(index_jobs, "stage_batch", inspect_stage)
        tick()
    if engine().dialect.name == "postgresql":
        assert isinstance(binds[0], Connection) and binds[0].closed
        assert binds[-1] is engine()
    active = status(client, url)[0]
    assert active["status"] == "active" and active["done"] == active["total"]
    assert active["reused"] == total == active["total"] - 1
    with Session(engine()) as s:
        generation = retrieval.active(s, project["id"], "memory")
        assert len(index_jobs.fingerprints(s, generation)) == active["total"]


@pytest.mark.skipif(os.getenv("NOVEL_OS_TEST_PGVECTOR") != "1", reason="PostgreSQL lock")
def test_staging_lock_excludes_second_writer_until_rollback(client):
    with Session(engine()) as s, Session(engine()) as other:
        index_pacing.writer(s)
        probe = text("SELECT pg_try_advisory_xact_lock(hashtext(current_schema()), hashtext('novelos.index.stage'))")
        assert not other.scalar(probe)
        assert other.scalar(text("SELECT 1")) == 1
        s.rollback()
        assert other.scalar(probe)
        other.commit()
        assert s.scalar(probe)


def test_failed_batch_rolls_back_rows_and_progress(client, indexed, monkeypatch):  # noqa: F811
    url, tick = indexed
    original = build(client, url)
    tick()
    candidate = build(client, url)
    copy = index_jobs.copy_batch
    attempted = []

    def fail_after_flush(s, g, source, batch):
        copy(s, g, source, batch)
        s.flush()
        attempted.append(index_jobs.fingerprints(s, g))
        raise ValueError("Synthetic interruption")

    with monkeypatch.context() as patch:
        patch.setattr(index_jobs, "copy_batch", fail_after_flush)
        tick()
    assert len(attempted) == 1 and len(attempted[0]) == original["total"]
    with Session(engine()) as s:
        staging = s.get(IndexGeneration, candidate["id"])
        assert staging.status == "failed" and not index_jobs.fingerprints(s, staging)
        assert staging.progress["done"] == staging.progress["reused"] == 0
        assert retrieval.active(s, staging.project_id, staging.kind).id == original["id"]
    command(client, url, candidate["id"], "resume")
    tick()
    assert status(client, url)[0]["reused"] == original["total"]
