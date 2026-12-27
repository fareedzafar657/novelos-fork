"""Check the PostgreSQL shortlist against the exhaustive, traced ranking path."""
import os

import pytest
from sqlalchemy import text
from sqlmodel import Session, select
from test_hybrid_search import add, root, search
from test_release_policy import approve, publish, setup, source, submit
from test_retrieval_scale import seed
from test_universe_membership import change

from server.db import engine
from server.models import Agent, IndexGeneration, IndexVector, Memory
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
