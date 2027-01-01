"""Disposable projects, synthetic English and Japanese examples, no live provider."""

import json
from types import SimpleNamespace

import pytest
from sqlmodel import Session, select
from test_dispatch_policy import configure
from test_release_policy import approve, ok, publish, setup, source, submit
from test_universe_membership import change

from scripts.eval.suites.retrieval import CASES, MODES, TEXTS, fixture_vector
from server import jobs, llm
from server.db import engine
from server.models import Agent, Connection, IndexVector, Memory, Run
from server.recovery import recover_interrupted
from server.services import index_jobs, retrieval

PROFILE = {"kind": "memory", "provider": "ollama", "model": "synthetic", "dimension": 3}


def root(project):
    return "/api/projects/" + project["id"]


def add(client, url, body, **fields):
    return ok(client.post(url + "/memory", json={"content": body, **fields}))


def search(client, url, query, **fields):
    return ok(client.post(url + "/retrieval/search", json={"query": query, **fields}))


def build(client, url, **fields):
    return ok(client.post(url + "/retrieval/indexes", json={**PROFILE, **fields}))


def command(client, url, key, action):
    return ok(client.post(url + "/retrieval/indexes/" + key, json={"action": action}))


def status(client, url):
    return ok(client.get(url + "/retrieval/indexes"))


@pytest.fixture
def indexed(client, project, monkeypatch):
    pending = []
    monkeypatch.setattr(jobs, "_index_pool", SimpleNamespace(submit=lambda fn, *args: pending.append((fn, args))))
    monkeypatch.setattr(retrieval, "encode", lambda s, pid, p, value, **kw: fixture_vector(value))
    url = root(project)
    for body in TEXTS:
        add(client, url, body)

    def tick():
        fn, args = pending.pop(0)
        fn(*args)

    return url, tick


def test_compare_and_incremental(client, indexed):
    url, tick = indexed
    add(client, url, TEXTS[1])
    old = build(client, url)
    assert old["total"] == 3
    tick()
    assert status(client, url)[0]["status"] == "active"
    for query, target in CASES:
        for mode in MODES:
            result = search(client, url, query, mode=mode)
            hits = result["hits"]
            assert len({h["text"] for h in hits}) == len(hits)
            if mode != "lexical" or (target == 0 and "courier" in query) or "橋" in query:
                assert hits and hits[0]["text"] == TEXTS[target], result
    new = add(client, url, "A new courier arrived.")
    candidate = build(client, url)
    assert candidate["total"] == 4
    assert any(h["id"] == new["id"] for h in search(client, url, "arrived")["hits"])
    assert search(client, url, "river", mode="vector")["hits"][0]["text"] == TEXTS[1]
    tick()
    assert status(client, url)[0]["reused"] == 3
    client.delete(url + "/memory/" + new["id"]).raise_for_status()
    command(client, url, old["id"], "rollback")
    assert all(h["id"] != new["id"] for h in search(client, url, "courier")["hits"])


def test_refresh_history_and_chapter_isolation(client, project, indexed):
    url, tick = indexed
    pid = project["id"]
    add(client, url, "courier modern", chapter=6)
    old = build(client, url)
    tick()
    with Session(engine()) as s:
        agent = Agent(project_id=pid, role="scribe", name="Private")
        s.add(agent)
        s.flush()
        for label, start, owner in [("legacy", 1, None), ("empty", 6, None), ("private", 1, agent.id)]:
            s.add(Memory(project_id=pid, kind="fact", content="courier " + label, agent_id=owner,
                         chapter=start, valid_from_chapter=start, valid_to_chapter=6))
        s.commit()

    def lookup(chapter):
        return search(client, url, "courier", mode="vector", kind="memory", chapter=chapter)

    assert lookup(5)["coverage"]["memory"] == "partial"
    assert build(client, url)["total"] == 5
    tick()
    assert status(client, url)[0]["reused"] == 4
    for chapter, expected in [(1, "legacy"), (5, "legacy"), (6, "modern"), (None, "modern"), (5, "legacy")]:
        result = lookup(chapter)
        assert result["coverage"]["memory"] == "ready"
        assert [h["text"] for h in result["hits"] if h["text"] not in TEXTS] == ["courier " + expected]
    command(client, url, old["id"], "rollback")
    assert lookup(5)["coverage"]["memory"] == "partial"
    assert "modern" not in str(lookup(5)["hits"])


def test_restart_pause_cancel_validation_and_revocation(client, indexed, monkeypatch):
    url, tick = indexed
    first = build(client, url)
    command(client, url, first["id"], "pause")
    tick()
    assert status(client, url)[0]["status"] == "paused"
    resumed = command(client, url, first["id"], "resume")
    assert recover_interrupted(inline=True)["resumed"] == 1
    tick()
    assert status(client, url)[0]["status"] == "active"
    with Session(engine()) as s:
        assert s.get(Run, resumed["run"]).status == "done"
    bad = build(client, url, version="2")
    command(client, url, bad["id"], "cancel")
    tick()
    assert status(client, url)[0]["status"] == "cancelled"
    command(client, url, bad["id"], "resume")
    with monkeypatch.context() as patch:
        patch.setattr(index_jobs, "validate", lambda *args: (_ for _ in ()).throw(ValueError("bad")))
        tick()
    assert [r["status"] for r in status(client, url)] == ["failed", "active"]
    command(client, url, bad["id"], "resume")
    tick()
    assert status(client, url)[0]["status"] == "active"
    mid = search(client, url, "river", mode="vector")["hits"][0]["id"]
    client.delete(url + "/memory/" + mid).raise_for_status()
    command(client, url, first["id"], "rollback")
    assert not search(client, url, "river", mode="vector")["hits"]


def test_scoped_fallback_and_content_change(client, indexed, project, monkeypatch):
    url, tick = indexed
    build(client, url)
    tick()
    mid = search(client, url, "river", mode="vector")["hits"][0]["id"]
    ok(client.patch(url + "/memory/" + mid, json={"content": "Snow"}))
    assert not search(client, url, "river", mode="vector")["hits"]
    add(client, url, "future courier", chapter=8)
    assert "future" not in str(search(client, url, "courier", chapter=2))
    assert not search(client, url, "courier", branch="other")["hits"]
    other = ok(client.post("/api/projects", json={"title": "B"}))
    assert not search(client, root(other), "courier")["hits"]
    monkeypatch.setattr(retrieval, "encode", lambda *a, **kw: (_ for _ in ()).throw(ValueError()))
    fallback = search(client, url, "letter")
    assert fallback["fallback"] and fallback["hits"]
    vector = search(client, url, "letter", mode="vector")
    assert vector["coverage"]["memory"] == "unavailable"
    assert not vector["hits"] and not vector["fallback"]
    ok(client.post(url + "/access/protect"))
    assert not search(client, url, "courier")["hits"]
    assert client.post(url + "/retrieval/indexes", json=PROFILE).status_code == 403


def test_release_and_structured_ambiguity(client, project):
    url = root(project)
    lib, sources = setup(client)
    rid = source(client, sources, "Atlas")
    one = submit(client, lib, rid, subject="River Pass", aliases=["川口", "Pass"])
    two = submit(client, lib, rid, subject="East Pass", aliases=["Pass"])
    approve(client, lib, one, two)
    version = publish(client, lib)
    assert not search(client, url, "川口")["hits"]
    change(client, project, version)
    assert "structured" in search(client, url, "川口")["hits"][0]["ranks"]
    assert search(client, url, "Pass")["ambiguity"] == ["East Pass", "River Pass"]
    assert search(client, url, "Pass name")["sufficiency"]["decision"] == "clarify"
    assert client.post(url + "/retrieval/indexes", json={**PROFILE, "kind": "library"}).status_code == 409
    client.post(sources + "/" + rid + "/remove").raise_for_status()
    assert not search(client, url, "川口")["hits"]


def test_guarded_embedding(client, project, monkeypatch):
    import httpx

    pid = project["id"]
    monkeypatch.delenv("NOVEL_OS_NO_EMBED", raising=False)
    seen = []

    def reply(request):
        assert json.loads(request.content)["truncate"] is False
        seen.append(request.url.path)
        return httpx.Response(200, json={"embeddings": [[3, 4, 0]]})

    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(reply), **kw))
    profile = retrieval.Profile(**PROFILE)
    with Session(engine()) as s:
        s.add(Connection(provider="ollama", base_url="http://localhost:11434"))
        s.commit()
        with pytest.raises(llm.LLMError):
            retrieval.encode(s, pid, profile, "passage", background=True)
        assert not seen
        configure(client, pid, [{"operation": "embedding", "model": "synthetic", "billing": "local",
                                 "provider": "ollama", "background": True, "manuscript": True}])
        assert retrieval.encode(s, pid, profile, "passage", background=True) == [0.6, 0.8, 0]
        with pytest.raises(llm.LLMError):
            retrieval.encode(s, pid, profile, "private query", background=False)
    assert seen == ["/api/embed"]


def test_pinned_library_rollback_cannot_restore_withdrawn_text(client, indexed, project):
    import hashlib

    from test_source_isolation import REF

    url, tick = indexed
    lib, sources = setup(client)
    content = b"The courier arrived."
    meta = dict(REF, family="guide", destination="candidate", storage="managed", filename="day.txt",
                digest=hashlib.sha256(content).hexdigest(), rights=["retain", "extract", "embed"])
    preview = ok(client.post(sources + "/preview", json=meta))
    rid = ok(client.post(sources + "/register",
                         data={"metadata": json.dumps(meta), "confirmation": preview["confirmation"]},
                         files={"file": ("day.txt", content)}))["id"]
    claim = submit(client, lib, rid, value="The courier arrived.")
    approve(client, lib, claim)
    change(client, project, publish(client, lib))
    first = build(client, url, kind="library")
    tick()
    build(client, url, kind="library", version="two")
    tick()
    assert search(client, url, "letter", mode="vector", kind="library")["hits"][0]["id"] == claim["fact"]
    client.post(sources + "/" + rid + "/remove").raise_for_status()
    command(client, url, first["id"], "rollback")
    for mode in MODES:
        assert not search(client, url, "courier", mode=mode, kind="library")["hits"]


def test_pause_after_checkpoint_and_mid_query_revocation(client, indexed, monkeypatch):
    url, tick = indexed
    generation = build(client, url)
    calls = []

    def encode(s, pid, profile, value, **kw):
        calls.append(value)
        if len(calls) == 2:
            command(client, url, generation["id"], "pause")
        return fixture_vector(value)

    monkeypatch.setattr(retrieval, "encode", encode)
    tick()
    assert status(client, url)[0]["done"] == 1
    command(client, url, generation["id"], "resume")
    tick()
    assert status(client, url)[0]["status"] == "active"
    assert calls.count(calls[0]) == 1
    mid = search(client, url, "letter")["hits"][0]["id"]

    def withdraw(*args, **kw):
        client.delete(url + "/memory/" + mid).raise_for_status()
        return [1, 0, 0]

    monkeypatch.setattr(retrieval, "encode", withdraw)
    result = client.post(url + "/retrieval/search", json={"query": "letter"})
    assert result.status_code == 409 and TEXTS[0] not in result.text


def test_external_route_requires_metered_grant_and_limit(client, project, monkeypatch):
    import httpx
    from test_dispatch_policy import GRANT, LIMIT

    monkeypatch.delenv("NOVEL_OS_NO_EMBED", raising=False)
    pid = project["id"]
    seen = []

    def respond(request):
        assert "truncate" not in json.loads(request.content)
        seen.append(str(request.url))
        return httpx.Response(200, json={"data": [{"embedding": [0, 1, 0]}]})

    real = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: real(transport=httpx.MockTransport(respond), **kw))
    route = llm.Route("openai", "synthetic", api_key="fake")
    configure(client, pid, [dict(GRANT, operation="embedding", model="synthetic")], [LIMIT])
    assert llm.embed_text(route, pid, "query", background=False, manuscript=True, source=True) == [0, 1, 0]
    with pytest.raises(llm.LLMError):
        llm.embed_text(route, pid, "query", background=False, manuscript=True, source=True)
    assert seen == ["https://api.openai.com/v1/embeddings"]


def test_rank_across_profiles_and_budget():
    docs = [retrieval.Document("a", "memory", "First", "fact"),
            retrieval.Document("b", "library", "Second", "verified"),
            retrieval.Document("c", "library", "Second", "verified"),
            retrieval.Document("d", "memory", "川" * 45, "fact")]
    hits = retrieval.rank(docs, retrieval.Query(query="X", mode="vector", budget=100),
                          {"a": 0.5, "b": 0.9, "c": 0.8, "d": 0.2})
    assert len(hits) == 2
    assert all(h["ranks"]["vector"] == 1 for h in hits)


def test_agent_recall_uses_active_profile_and_rechecks_before_dispatch(client, indexed, monkeypatch):
    url, tick = indexed
    build(client, url)
    tick()
    recalled = ok(client.post(url + "/memory/recall", json={"query": "river", "k": 1}))
    assert recalled[0]["content"] == TEXTS[1]
    for record in ok(client.get(url + "/memory")):
        client.delete(url + "/memory/" + record["id"]).raise_for_status()
    add(client, url, "A freshly approved observation")
    monkeypatch.setattr(retrieval, "encode", lambda *args, **kw: pytest.fail("No eligible indexed vector"))
    result = search(client, url, "freshly")
    assert result["fallback"] and result["hits"][0]["text"] == "A freshly approved observation"


@pytest.mark.parametrize("bad", [[0, 0, 0], [1, 0], [1, float("nan"), 0], [True, 0, 0]])
def test_invalid_embeddings_are_not_activated(bad):
    with pytest.raises(ValueError):
        retrieval.normalized(bad, 3)


def test_attribute_recall_when_index_falls_back(client, indexed, monkeypatch):
    url, tick = indexed
    build(client, url)
    tick()
    assert status(client, url)[0]["status"] == "active"
    add(client, url, "The banner was silk.", chapter=1)
    add(client, url, "The flag was torn.", chapter=1)
    add(client, url, "The flag was made of cotton.", chapter=4)
    monkeypatch.setattr(retrieval, "encode", lambda *a, **kw: (_ for _ in ()).throw(ValueError()))
    query = "What material was the flag?"
    result = search(client, url, query, chapter=2)
    assert result["coverage"]["memory"] == "unavailable"
    assert result["fallback"] and result["hits"][0]["text"] == "The banner was silk."
    rows = ok(client.post(url + "/memory/recall", json={"query": query, "k": 3, "as_of": 2}))
    assert rows[0]["content"] == "The banner was silk."
    assert "cotton" not in str(rows)


def test_related_terms_need_a_subject_and_leave_literal_matches_first():
    docs = [retrieval.Document("exact", "memory", "The ship is gold.", "fact"),
            retrieval.Document("related", "memory", "The boat is gold.", "fact"),
            retrieval.Document("other", "memory", "The house is gold.", "fact"),
            retrieval.Document("library", "library", "The boat is gold.", "verified")]
    scores = retrieval.lexical(docs, "What colour is the ship?")
    assert set(scores) == {"exact", "related"}
    assert scores["exact"] > scores["related"]
    assert not retrieval.lexical(docs, "What hue is the tower?")
    assert not retrieval.lexical(docs, "What hue?")
    assert set(retrieval.lexical(docs, "ship")) == {"exact"}


def test_attribute_breaks_a_tie_for_a_subject_outside_the_vocabulary():
    docs = [retrieval.Document("a", "memory", "The locket is missing.", "fact"),
            retrieval.Document("b", "memory", "The locket is oval.", "fact")]
    scores = retrieval.lexical(docs, "What shape is the locket?")
    assert scores["b"] > scores["a"]


def test_rollback_rechecks_saved_vectors_and_keeps_active_generation(client, indexed):
    url, tick = indexed
    previous = build(client, url)
    tick()
    current = build(client, url, version="2")
    tick()
    with Session(engine()) as s:
        row = s.exec(select(IndexVector).where(IndexVector.generation_id == previous["id"])).first()
        for bad in ([0, 0, 0], [1, 0], [2, 0, 0], None):
            if bad is None:
                s.delete(row)
            else:
                row.values = bad
                s.add(row)
            s.commit()
            response = client.post(url + "/retrieval/indexes/" + previous["id"], json={"action": "rollback"})
            assert response.status_code == 409
            assert {g["id"]: g["status"] for g in status(client, url)} == {
                current["id"]: "active", previous["id"]: "previous"}
            assert search(client, url, "river", mode="vector")["hits"][0]["text"] == TEXTS[1]


def test_profile_change_keeps_search_and_writes_available(client, indexed, monkeypatch):
    url, tick = indexed
    build(client, url)
    tick()
    old = search(client, url, "river", mode="vector")["hits"][0]["id"]
    candidate = build(client, url, version="2")
    seen = []
    checked = []

    def during_build(s, pid, profile, value, *, background):
        if not background:
            assert profile.version == "1"
            return fixture_vector(value)
        seen.append(value)
        if len(seen) == 1:
            assert search(client, url, "river", mode="vector")["hits"][0]["id"] == old
            client.delete(url + "/memory/" + old).raise_for_status()
            new = add(client, url, "Orchard blossoms arrived.")
            assert search(client, url, "blossoms")["hits"][0]["id"] == new["id"]
            assert not search(client, url, "river", mode="vector")["hits"]
            checked.append(True)
        return fixture_vector(value)

    with monkeypatch.context() as patch:
        patch.setattr(retrieval, "encode", during_build)
        tick()
    assert checked == [True]
    assert [r["status"] for r in status(client, url)] == ["failed", "active"]
    command(client, url, candidate["id"], "resume")
    tick()
    assert status(client, url)[0]["status"] == "active"
    assert not search(client, url, "river", mode="vector")["hits"]
