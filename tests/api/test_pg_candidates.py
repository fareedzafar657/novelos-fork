"""Check the PostgreSQL shortlist against the exhaustive, traced ranking path."""
import os
from dataclasses import replace

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session, select
from test_hybrid_search import add, root, search
from test_release_policy import approve, publish, setup, source, submit
from test_retrieval_scale import seed
from test_universe_membership import change

from server.db import engine
from server.models import Agent, IndexGeneration, IndexVector, Memory, ProjectAccess
from server.models.story_state import StoryRecord
from server.services import pg_candidates, retrieval

pytestmark = pytest.mark.skipif(os.getenv("NOVEL_OS_TEST_PGVECTOR") != "1", reason="requires pgvector")


@pytest.fixture
def large(client, project, monkeypatch):
    pid = project["id"]
    seed(pid, 1100)
    monkeypatch.setattr(retrieval, "encode", lambda *a, **kw: [1.0, 0.0, 0.0])
    return pid, root(project)


def compare(pid, query, **fields):
    q = retrieval.Query(query=query, **fields)
    with Session(engine()) as s:
        if q.mode == "lexical":
            assert pg_candidates.large_scope(s, pid, q.agent, q.chapter)
        else:
            assert pg_candidates.scope(s, pid, q.agent, q.chapter)
        expected = retrieval.search(s, pid, q, trace={})
        settings = text("SELECT current_setting('enable_nestloop'), current_setting('enable_hashagg'), "
                        "current_setting('work_mem')")
        before = s.execute(settings).one()
        result = retrieval.search(s, pid, q)
        assert s.execute(settings).one() == before
        assert result == expected
        return result


def test_candidate_ranking_and_visibility(client, large, monkeypatch):
    pid, url = large
    for body in ("The red gate", "A blue doorway", "港の灯台", "ＭＯＯＮＳＴＯＮＥ", "Tōri"):
        add(client, url, body)
    add(client, url, "Moonstone future", chapter=7)
    with Session(engine()) as s:
        s.add(Memory(project_id=pid, content="Moonstone expired", kind="fact", valid_to_chapter=5))
        s.commit()
    for query in ("what colour is the entrance", "港", "Tori", "Harbor record 9", "moonstone"):
        compare(pid, query, mode="lexical")
    for mode in ("hybrid", "vector"):
        response = compare(pid, "Moonstone", kind="memory", mode=mode, chapter=5)
        assert response["coverage"]["memory"] == "partial"
        assert "future" not in str(response) and "expired" not in str(response)
    monkeypatch.setattr(retrieval, "encode", lambda *a, **kw: [0.0, 1.0, 0.0])
    compare(pid, "record", mode="vector")
    compare(pid, "Moonstone", mode="hybrid", limit=2, budget=100)
    assert not search(client, url, "Moonstone", branch="other")["hits"]
    assert not search(client, url, "Moonstone", perspective="other")["hits"]


def test_indexed_history_matches_exhaustive_across_chapters(large):
    pid, _ = large
    with Session(engine()) as s:
        generation = s.exec(select(IndexGeneration)).one()
        for body, start, end in [("Beacon old", 1, 6), ("Beacon new", 6, None)]:
            item = Memory(project_id=pid, content=body, kind="fact", valid_from_chapter=start, valid_to_chapter=end)
            s.add(item)
            doc = retrieval.Document(item.id, "memory", body, "fact")
            s.add(IndexVector(project_id=pid, generation_id=generation.id, values=[1, 0, 0],
                              fingerprint=doc.fingerprint))
        s.commit()
    for chapter, expected in [(5, "Beacon old"), (6, "Beacon new"), (None, "Beacon new"), (1, "Beacon old")]:
        for mode in ("hybrid", "vector"):
            result = compare(pid, "Beacon", kind="memory", mode=mode, chapter=chapter)
            assert result["coverage"]["memory"] == "ready"
            assert [h["text"] for h in result["hits"] if h["text"].startswith("Beacon")] == [expected]


def test_private_memory_and_encoder_failure(large, monkeypatch):
    pid, _ = large
    with Session(engine()) as s:
        agent = Agent(project_id=pid, name="Harbor", role="scribe")
        s.add(agent)
        s.flush()
        agent_id = agent.id
        s.add(Memory(project_id=pid, content="agentonlymarker", agent_id=agent_id, kind="fact"))
        s.commit()
    assert not compare(pid, "agentonlymarker", mode="lexical")["hits"]
    assert compare(pid, "agentonlymarker", mode="lexical", agent=agent_id)["hits"]

    def unavailable(*args, **kwargs):
        raise ValueError("Synthetic encoder failure")

    monkeypatch.setattr(retrieval, "encode", unavailable)
    result = compare(pid, "Moonstone", mode="hybrid")
    assert result["fallback"] and result["hits"][0]["text"] == "Moonstone lighthouse"


def test_candidate_fingerprints_and_missing_coverage(client, large, monkeypatch):
    pid, url = large
    body = '雪 "gate"\nmap\\route\t港'
    item = add(client, url, body)
    with Session(engine()) as s:
        generation = s.exec(select(IndexGeneration)).one()
        s.execute(text("DELETE FROM indexvector"))
        s.add(IndexVector(project_id=pid, generation_id=generation.id, values=[1, 0, 0],
                          fingerprint=retrieval.Document(item["id"], "memory", body, "fact").fingerprint))
        s.commit()
    assert compare(pid, "unrelated", mode="vector")["hits"][0]["text"] == body
    client.delete(url + "/memory/" + item["id"]).raise_for_status()
    monkeypatch.setattr(retrieval, "encode", lambda *a, **kw: pytest.fail("No eligible indexed memory"))
    result = compare(pid, "Moonstone")
    assert result["fallback"] and result["coverage"]["memory"] == "awaiting refresh"


def test_candidate_library_fusion_and_ambiguity(client, project, large):
    pid, _ = large
    lib, sources = setup(client)
    rid = source(client, sources, "Atlas")
    a = submit(client, lib, rid, subject="River Pass", aliases=["Moonstone", "Pass"])
    b = submit(client, lib, rid, subject="East Pass", aliases=["Pass"])
    approve(client, lib, a, b)
    change(client, project, publish(client, lib))
    assert compare(pid, "Pass")["ambiguity"]
    assert {h["kind"] for h in compare(pid, "Moonstone")["hits"]} == {"library", "memory"}


def test_candidate_changes_and_protected_fallback(client, large, monkeypatch):
    pid, url = large
    with Session(engine()) as s:
        s.add(StoryRecord(project_id=pid, memory_id="1"))
        s.flush()
        assert pg_candidates.scope(s, pid, "", None) is None
        s.rollback()

    def change_scope(*args, **kwargs):
        client.patch(url + "/memory/1100", json={"content": "Replaced"}).raise_for_status()
        return [1.0, 0.0, 0.0]

    monkeypatch.setattr(retrieval, "encode", change_scope)
    result = client.post(url + "/retrieval/search", json={"query": "Moonstone"})
    assert result.status_code == 409 and "lighthouse" not in result.text
    client.post(url + "/access/protect").raise_for_status()
    assert not search(client, url, "Replaced")["hits"]


def test_selective_search_avoids_full_materialization(large, monkeypatch):
    pid, _ = large
    original = retrieval.rank

    def check_shortlist(docs, *args, **kwargs):
        assert len(docs) < 200
        assert kwargs["corpus_size"] == 1100
        return original(docs, *args, **kwargs)

    monkeypatch.setattr(retrieval, "rank", check_shortlist)
    monkeypatch.setattr(retrieval, "documents", lambda *a: pytest.fail("Full memory scan in Python"))
    with Session(engine()) as s:
        result = retrieval.search(s, pid, retrieval.Query(query="Moonstone", kind="memory"))
        assert result["coverage"]["memory"] == "ready"
        assert result["hits"][0]["text"] == "Moonstone lighthouse"


def test_lexical_ranking_without_vector_snapshot(large, monkeypatch):
    pid, _ = large
    monkeypatch.setattr(pg_candidates, "_snapshot", lambda *a: pytest.fail("Full version sort"))
    monkeypatch.setattr(retrieval, "encode", lambda *a, **kw: pytest.fail("Encoder called"))
    with Session(engine()) as s:
        s.add(Memory(project_id=pid, kind="fact", content="Moonstone future", valid_from_chapter=7))
        s.add(Memory(project_id=pid, kind="fact", content="Moonstone expired", valid_to_chapter=5))
        s.commit()
    for query in ("Moonstone", "record", "absent", " ".join(f"word{i}" for i in range(18))):
        result = compare(pid, query, kind="memory", mode="lexical", chapter=5)
        assert "future" not in str(result) and "expired" not in str(result)
    with Session(engine()) as s:
        s.execute(text("UPDATE memory SET content='Replacement' WHERE project_id=:pid AND id='1100'"), {"pid": pid})
        q = retrieval.Query(query="Moonstone", kind="memory", mode="lexical", chapter=5)
        assert not retrieval.search(s, pid, q)["hits"]


@pytest.mark.parametrize("change", [
    "unrelated", "nonmatch", "edit", "same-text", "new-match", "count", "protect", "bind",
])
def test_lexical_concurrent_commit(client, large, monkeypatch, change):
    pid, _ = large
    other = client.post("/api/projects", json={"title": "Separate book"}).json()["id"]
    read = pg_candidates.lexical_rows
    calls = []

    def interrupt(s, params, wanted):
        result = read(s, params, wanted)
        calls.append(True)
        if len(calls) == 1:
            with Session(engine()) as writer:
                if change == "protect":
                    writer.add(ProjectAccess(project_id=pid))
                elif change == "bind":
                    writer.add(StoryRecord(project_id=pid, memory_id="1"))
                elif change in ("unrelated", "count"):
                    book = other if change == "unrelated" else pid
                    writer.add(Memory(project_id=book, kind="fact", content="Harbor"))
                elif change in ("nonmatch", "same-text"):
                    writer.execute(text("UPDATE memory SET importance=0.8 WHERE project_id=:pid AND id=:key"),
                                   {"pid": pid, "key": "1" if change == "nonmatch" else "1100"})
                else:
                    writer.execute(text("UPDATE memory SET content='Moonstone changed' "
                                        "WHERE project_id=:pid AND id=:key"),
                                   {"pid": pid, "key": "1" if change == "new-match" else "1100"})
                writer.commit()
        return result

    monkeypatch.setattr(pg_candidates, "lexical_rows", interrupt)
    q = retrieval.Query(query="Moonstone", kind="memory", mode="lexical")
    with Session(engine()) as s:
        if change in ("unrelated", "nonmatch"):
            assert retrieval.search(s, pid, q)["hits"][0]["text"] == "Moonstone lighthouse"
        else:
            with pytest.raises(retrieval.HTTPException) as exc:
                retrieval.search(s, pid, q)
            assert exc.value.status_code == 409
    assert len(calls) == 2


def test_reuse_requires_same_scope_vector_and_view(large, monkeypatch):
    pid, _ = large
    calls = []
    encoded = []
    vector = [1.0, 0.0, 0.0]

    def encode(*args, **kwargs):
        encoded.append(True)
        return vector.copy()

    original = pg_candidates._NEAREST
    execute = Session.execute

    def count(self, statement, *args, **kwargs):
        if statement is original:
            calls.append(True)
        return execute(self, statement, *args, **kwargs)

    monkeypatch.setattr(retrieval, "encode", encode)
    monkeypatch.setattr(Session, "execute", count)
    q = retrieval.Query(query="Moonstone", kind="memory")
    # Pin the connection across transactions. Unrelated Docker test schemas
    # share the PostgreSQL snapshot counter, so freeze only the reuse phase.
    with engine().connect() as connection, Session(connection) as s:
        s.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
        first = retrieval.search(s, pid, q)
        assert first["coverage"]["memory"] == "ready"
        assert retrieval.search(s, pid, q) == first
        assert len(calls) == 1 and len(encoded) == 2
        entry = s.connection().info[pg_candidates._SLOT]
        assert "Moonstone" not in repr(entry)
        assert 0 < len(entry.matches) <= 256
        assert retrieval.search(s, pid, q.model_copy(update={"chapter": 4})) == first
        assert len(calls) == 2
        vector[:] = [0.0, 1.0, 0.0]
        retrieval.search(s, pid, q.model_copy(update={"chapter": 4}))
        assert len(calls) == 3
        vector[:] = [1.0, 0.0, 0.0]
        assert retrieval.search(s, pid, q) == first
        s.rollback()  # resume READ COMMITTED for the external edit
        # A separate committed vector edit leaves every memory version intact.
        with Session(engine()) as writer:
            writer.execute(text("""DELETE FROM indexvector WHERE project_id=:pid
                                   AND "values"::text='[1,0,0]'"""), {"pid": pid})
            writer.commit()
        result = retrieval.search(s, pid, q)
        assert result["coverage"]["memory"] == "partial"
        assert len(calls) == 5
        s.execute(text("UPDATE memory SET content='Gone' WHERE id='1100' AND project_id=:pid"), {"pid": pid})
        assert pg_candidates._view(s, {}) is None
        assert "Moonstone lighthouse" not in str(retrieval.search(s, pid, q))
        assert len(calls) == 6


def test_unrelated_commit_during_lookup_retains_verified_scores(large, monkeypatch):
    pid, _ = large
    original = pg_candidates.Scope.unchanged
    checks = []

    def interrupt(scope, session):
        assert scope.recent and scope.recent.matches
        with Session(engine()) as other:
            other.execute(text("SELECT pg_current_xact_id()"))
            other.commit()
        assert scope.tracked and pg_candidates._project_view(session, scope.params) == scope.recent.view
        checks.append(True)
        return original(scope, session)

    monkeypatch.setattr(pg_candidates.Scope, "unchanged", interrupt)
    with Session(engine()) as s:
        info = s.connection().info
        info.pop(pg_candidates._SLOT, None)
        result = retrieval.search(s, pid, retrieval.Query(query="Moonstone", kind="memory"))
        assert checks == [True]
        assert info[pg_candidates._SLOT].matches
        assert result["hits"][0]["text"] == "Moonstone lighthouse"
        assert result["coverage"]["memory"] == "ready" and not result["fallback"]


def test_shortlist_expiry_generation_and_edit_during_warm_lookup(client, large, monkeypatch):
    pid, _ = large
    q = retrieval.Query(query="Moonstone", kind="memory")
    with engine().connect() as connection, Session(connection) as s:
        s.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
        assert retrieval.search(s, pid, q)["hits"]
        info = s.connection().info
        entry = info[pg_candidates._SLOT]
        scope = pg_candidates.scope(s, pid, "", None)
        assert scope.recent is entry
        assert scope.tracked and entry.candidate_ids
        with monkeypatch.context() as local:
            local.setattr(pg_candidates, "_terms", lambda *args: pytest.fail("unexpected lexical rescan"))
            assert retrieval.search(s, pid, q)["hits"]
        assert list(scope.candidates(s, {"unrelated"}, {})) == []
        gid = retrieval.active(s, pid, "memory").id
        first = scope.nearest(s, gid, [1, 0, 0])
        for i in range(1, 4):
            scope.nearest(s, gid, [1, i, 0])
        assert len(scope.recent.previous) == 3
        before = scope.recent
        assert scope.nearest(s, gid, [1, 0, 0]) == first
        assert scope.recent is before
        assert scope.unchanged(s)
        assert pg_candidates.scope(s, pid, "", None).recent.previous == before.previous
        assert scope.nearest(s, "different-generation", [1.0, 0.0, 0.0]) == ({}, "awaiting refresh")
        info[pg_candidates._SLOT] = replace(entry, expires=0)
        assert pg_candidates.scope(s, pid, "", None).recent.matches == ()
        assert retrieval.search(s, pid, q)["hits"]
        assert info[pg_candidates._SLOT].matches
        s.rollback()
        # Another book can ingest text and vectors without losing these scores.
        other_pid = client.post("/api/projects", json={"title": "Other book"}).json()["id"]
        with Session(engine()) as other:
            other.add(Memory(project_id=other_pid, kind="fact", content="Other book"))
            generation = IndexGeneration(project_id=other_pid, kind="memory", profile={})
            other.add(generation)
            other.flush()
            other.add(IndexVector(project_id=other_pid, generation_id=generation.id,
                                  fingerprint="other", values=[0, 1, 0]))
            other.commit()
        assert pg_candidates.scope(s, pid, "", None).recent.matches == info[pg_candidates._SLOT].matches
        s.rollback()
        s.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ"))
        assert retrieval.search(s, pid, q)["hits"]
        s.rollback()

        def edit(*args, **kwargs):
            with Session(engine()) as writer:
                writer.execute(text("DELETE FROM memory WHERE project_id=:pid AND id='1100'"), {"pid": pid})
                writer.commit()
            return [1.0, 0.0, 0.0]

        monkeypatch.setattr(retrieval, "encode", edit)
        with pytest.raises(retrieval.HTTPException) as error:
            retrieval.search(s, pid, q)
        assert error.value.status_code == 409
        assert not retrieval.search(s, pid, q.model_copy(update={"mode": "lexical"}))["hits"]


def test_vector_edit_during_cached_lookup_requires_retry(large, monkeypatch):
    pid, _ = large
    query = retrieval.Query(query="Moonstone", kind="memory")
    with engine().connect() as connection, Session(connection) as s:
        assert retrieval.search(s, pid, query)["coverage"]["memory"] == "ready"
        assert connection.info[pg_candidates._SLOT].matches
        s.rollback()

        def edit_vector(*args, **kwargs):
            with Session(engine()) as writer:
                writer.execute(text("""
                    UPDATE indexvector SET "values" = '[0,1,0]'
                     WHERE project_id = :pid AND "values"::text = '[1,0,0]'
                """), {"pid": pid})
                writer.commit()
            return [1.0, 0.0, 0.0]

        monkeypatch.setattr(retrieval, "encode", edit_vector)
        with pytest.raises(retrieval.HTTPException) as error:
            retrieval.search(s, pid, query)
        assert error.value.status_code == 409
        assert not pg_candidates.scope(s, pid, "", None).recent.matches


def test_large_native_scoring_matches_serial_and_restores_planner(project, monkeypatch):
    pid = project["id"]
    seed(pid, 50_000)
    settings = text("SELECT current_setting('enable_bitmapscan'), "
                    "current_setting('min_parallel_table_scan_size')")
    execute = Session.execute
    observed = []

    def inspect(self, statement, *args, **kwargs):
        if statement is pg_candidates._NEAREST or statement is pg_candidates._JSON_NEAREST:
            observed.append(tuple(execute(self, settings).one()))
        return execute(self, statement, *args, **kwargs)

    monkeypatch.setattr(Session, "execute", inspect)
    with Session(engine()) as s:
        s.execute(text("SET LOCAL enable_bitmapscan = on"))
        s.execute(text("SET LOCAL min_parallel_table_scan_size = '8MB'"))
        gid = retrieval.active(s, pid, "memory").id
        scope = pg_candidates.scope(s, pid, "", None)
        assert scope.count == 50_000 and pg_candidates.has_native(s)
        scores, coverage = scope.nearest(s, gid, [1, 0, 0])
        assert coverage == "ready" and scores["50000"] == 1
        assert s.execute(settings).one() == ("on", "8MB")
        with pytest.raises(DBAPIError, match="different vector dimensions"):
            scope.nearest(s, gid, [1, 0])
        assert s.execute(settings).one() == ("on", "8MB")
        # All but one vector tie. Check the complete cutoff and duplicate IDs
        # against the serial JSON path without reusing the native shortlist.
        s.execute(text("SET LOCAL max_parallel_workers_per_gather = 0"))
        monkeypatch.setattr(pg_candidates, "has_native", lambda s: False)
        assert replace(scope, recent=None).nearest(s, gid, [1, 0, 0]) == (scores, coverage)
        assert observed == [("off", "2MB"), ("off", "2MB"), ("on", "8MB")]


def test_rank_first_requires_complete_coverage_and_visible_winners(large, monkeypatch):
    pid, _ = large
    probes = []
    execute = Session.execute

    def observe(session, statement, *args, **kwargs):
        if statement is pg_candidates._RANK_FIRST:
            probes.append("rank")
        if statement is pg_candidates._NEAREST:
            probes.append("full")
        return execute(session, statement, *args, **kwargs)

    monkeypatch.setattr(Session, "execute", observe)
    with Session(engine()) as s:
        gid = retrieval.active(s, pid, "memory").id
        # Exercise the large-book threshold on a small deterministic fixture.
        scope = replace(pg_candidates.scope(s, pid, "", None), count=50_000)
        scope.nearest(s, gid, [1, 0, 0])
        actual = scope.nearest(s, gid, [0, 1, 0])
        assert probes == ["full", "rank"]
        assert actual == replace(scope, recent=None).nearest(s, gid, [0, 1, 0])
        assert scope.unchanged(s)
        s.commit()
        # Leave the winning vector in the generation after its only visible
        # passage disappears. It must not displace the last eligible result.
        s.execute(text("DELETE FROM memory WHERE project_id=:pid AND content='Moonstone lighthouse'"), {"pid": pid})
        s.commit()
        scope = replace(pg_candidates.scope(s, pid, "", None), count=50_000)
        probes.clear()
        scope.nearest(s, gid, [0, 1, 0])
        actual = scope.nearest(s, gid, [1, 0, 0])
        assert probes == ["full", "rank", "full"]
        assert actual == replace(scope, recent=None).nearest(s, gid, [1, 0, 0])
        assert "1100" not in actual[0]


def test_quick_hybrid_timeout_restores_settings_and_keeps_current_keywords(large, monkeypatch):
    pid, _ = large
    execute = Session.execute

    def stall(session, statement, *args, **kwargs):
        if statement is pg_candidates._NEAREST:
            execute(session, text("SELECT pg_sleep(2)"))
        return execute(session, statement, *args, **kwargs)

    with Session(engine()) as s:
        s.execute(text("SET LOCAL statement_timeout = '900ms'"))
        s.connection().info.pop(pg_candidates._SLOT, None)
        query = retrieval.Query(query="Moonstone", kind="memory", quick=True)
        with monkeypatch.context() as local:
            local.setattr(Session, "execute", stall)
            result = retrieval.search(s, pid, query)
        assert result["fallback"] and result["coverage"]["memory"] == "scan interrupted"
        assert result["hits"][0]["text"] == "Moonstone lighthouse"
        assert s.scalar(text("SHOW statement_timeout")) == "900ms"
        assert not s.connection().info[pg_candidates._SLOT].matches
        s.execute(text("SET LOCAL statement_timeout = 0"))
        full = retrieval.search(s, pid, query.model_copy(update={"quick": False}))
        assert not full["fallback"] and full["coverage"]["memory"] == "ready"
        assert s.scalar(text("SHOW statement_timeout")) == "0"


def test_partial_index_preserves_full_top_120_and_duplicates(large):
    pid, _ = large
    with Session(engine()) as s:
        gid = s.scalar(text("SELECT id FROM indexgeneration WHERE project_id=:pid"), {"pid": pid})
        s.execute(text("DELETE FROM indexvector WHERE id::int < 500"))
        s.add(Memory(project_id=pid, kind="fact", content="Moonstone lighthouse", id="duplicate"))
        s.commit()
        scores, coverage = pg_candidates.scope(s, pid, "", None).nearest(s, gid, [1, 0, 0])
        assert coverage == "partial"
        assert scores["1100"] == scores["duplicate"] == 1.0
        assert len(set(s.scalars(text("SELECT content FROM memory WHERE id = ANY(:ids)"),
                                 {"ids": list(scores)}))) == 120
    compare(pid, "Moonstone", kind="memory", mode="vector")


def test_revision_rollback_move_and_trigger_fallback(client, large):
    pid, _ = large
    other = client.post("/api/projects", json={"title": "Second book"}).json()["id"]
    with Session(engine()) as s:
        def stamps():
            return [pg_candidates._project_view(s, {"pid": book}) for book in (pid, other)]

        start = stamps()
        assert all(start)
        move = text("UPDATE memory SET project_id=:other WHERE id='1'")
        s.execute(move, {"other": other})
        assert stamps() == [None, None]
        s.rollback()
        assert stamps() == start
        s.execute(move, {"other": other})
        s.commit()
        moved = stamps()
        assert all(before != after for before, after in zip(start, moved, strict=True))
        s.execute(text("UPDATE indexgeneration SET status='building' WHERE project_id=:pid"), {"pid": pid})
        s.commit()
        changed = stamps()
        assert changed[0] != moved[0] and changed[1] == moved[1]
        s.execute(text("ALTER TABLE memory DISABLE TRIGGER retrieval_update"))
        s.commit()
        assert stamps() == [None, None]
        assert not pg_candidates.scope(s, pid, "", None).tracked


def test_scoped_revision_skips_version_sorts_and_checks_access(large, monkeypatch):
    pid, _ = large
    monkeypatch.setattr(pg_candidates, "_snapshot", lambda *a: pytest.fail("Unexpected row sort"))
    with Session(engine()) as s:
        scope = pg_candidates.scope(s, pid, "", None)
        assert scope.tracked
        with Session(engine()) as writer:
            writer.execute(text("SELECT pg_current_xact_id()"))
            writer.commit()
            assert scope.unchanged(s)
            writer.add(ProjectAccess(project_id=pid))
            writer.commit()
            assert not scope.unchanged(s)


def test_coverage_probe_enforces_scope_and_generation(client, large, monkeypatch):
    pid, url = large
    other = client.post("/api/projects", json={"title": "Other book"}).json()["id"]
    with Session(engine()) as s:
        gid = retrieval.active(s, pid, "memory").id
        scope = pg_candidates.scope(s, pid, "", 5)
        assert scope.present(s, gid)
        assert not scope.present(s, "unknown")
        # Leave only a late fingerprint. A second generation still covers the
        # entire book, but none of its vectors can satisfy the active probe.
        previous = IndexGeneration(project_id=pid, kind="memory", profile={}, status="previous")
        s.add(previous)
        s.flush()
        s.execute(text("UPDATE indexvector SET generation_id=:other WHERE id <> '1100'"), {"other": previous.id})
        assert scope.present(s, gid)
        s.execute(text("UPDATE indexvector SET project_id=:other WHERE id='1100'"), {"other": other})
        assert not scope.present(s, gid)
        s.execute(text("UPDATE indexvector SET project_id=:pid WHERE id='1100'"), {"pid": pid})
        s.execute(text("UPDATE memory SET valid_from_chapter=6 WHERE id='1100'"))
        assert not scope.present(s, gid)
        assert pg_candidates.scope(s, pid, "", 6).present(s, gid)
        s.add(Memory(project_id=pid, kind="fact", content="Moonstone lighthouse", valid_to_chapter=5))
        s.flush()
        assert not scope.present(s, gid)
        s.commit()
    with monkeypatch.context() as patch:
        patch.setattr(retrieval, "encode", lambda *a, **kw: pytest.fail("No eligible indexed passage"))
        result = search(client, url, "Moonstone", kind="memory", chapter=5)
        assert result["coverage"]["memory"] == "awaiting refresh" and result["fallback"]
    with Session(engine()) as s:
        scope = pg_candidates.scope(s, pid, "", 6)
        s.add(ProjectAccess(project_id=pid))
        s.flush()
        assert not scope.present(s, gid)


def test_coverage_fallback_uses_full_scope_and_restores_settings(large, monkeypatch):
    pid, _ = large
    # Force the short probe to miss independently of PostgreSQL heap order.
    monkeypatch.setattr(pg_candidates, "_PRESENT", text("SELECT false"))
    settings = text("SELECT current_setting('enable_nestloop'), current_setting('work_mem')")
    with Session(engine()) as s:
        scope = pg_candidates.scope(s, pid, "", None)
        gid = retrieval.active(s, pid, "memory").id
        before = s.execute(settings).one()
        assert scope.present(s, gid)
        with monkeypatch.context() as patch:
            # An empty generation must return before the full-scope join.
            patch.setattr(pg_candidates, "_PRESENT_FALLBACK", text("SELECT true"))
            assert not scope.present(s, "empty")
        s.add(StoryRecord(project_id=pid, memory_id="1"))
        s.flush()
        assert not scope.present(s, gid)
        assert s.execute(settings).one() == before


def test_coverage_plan_with_memory_statistics_only(large):
    pid, _ = large
    with Session(engine()) as s:
        gid = retrieval.active(s, pid, "memory").id
        s.execute(text("ANALYZE memory"))
        params = {"pid": pid, "gid": gid, "agent": "", "chapter": None}
        plan = s.scalar(text("EXPLAIN (ANALYZE, BUFFERS, TIMING OFF, FORMAT JSON) "
                             + pg_candidates._PRESENT.text), params)[0]["Plan"]
        assert plan["Temp Written Blocks"] == 0
        nodes = [plan]
        probes = []
        while nodes:
            node = nodes.pop()
            if node.get("Relation Name") == "indexvector" and node["Actual Loops"]:
                probes.append(node)
            nodes.extend(node.get("Plans", []))
        assert probes
        assert all(node["Actual Rows"] <= 1 and node["Actual Loops"] == 1 for node in probes)
