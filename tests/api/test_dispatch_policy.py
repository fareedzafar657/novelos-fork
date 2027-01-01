"""Offline policy and concurrency checks, shared between SQLite and PostgreSQL."""

from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from types import SimpleNamespace

import pytest
from sqlmodel import Session

from core import llm_client
from server import jobs, llm
from server.db import engine
from server.models import Agent, Run
from server.services import dispatch_policy as dp

URL = "/api/settings/usage/"
GRANT = {"provider": "openai", "operation": "text", "fixed": 1500000, "manuscript": True, "source": True}
LIMIT = {"period": "day", "amount": 2000000}


def configure(client, scope, grants, limits=(), revision=0, override=""):
    response = client.put(URL + scope, json={"grants": grants, "limits": list(limits),
                                                 "revision": revision, "override": override})
    assert response.is_success, response.text
    return response.json()


def test_default_off_revoke_and_no_fallback(client, project, monkeypatch):
    pid = project["id"]
    sent = []
    adapter = SimpleNamespace(provider_name="openai", model="m", complete=lambda **kw: sent.append(kw))
    monkeypatch.setattr(llm, "client_for", lambda *a: adapter)
    agent = Agent(project_id=pid, name="test", role="scribe", provider="openai")
    with Session(engine()) as s:
        for i, grants in enumerate([[], [dict(GRANT, provider="other")], [dict(GRANT, source=False)],
                                    [dict(GRANT, manuscript=False)], [GRANT]]):
            configure(client, pid, grants, revision=i)
            with pytest.raises(dp.Denied):
                llm.complete(s, "private", "manuscript text", agent=agent)
        configure(client, pid, [dict(GRANT, background=True)], [LIMIT], revision=5)
        run = Run(project_id=pid, task="draft")
        s.add(run)
        s.commit()
        configure(client, pid, [GRANT], [LIMIT], revision=6)
        jobs._execute(run.id, pid, lambda _: llm.complete(s, "a", "b", agent=agent))
        s.refresh(run)
        assert run.output["status"] == "paused"
    assert not sent
    history = client.get(URL + pid)
    assert len(history.json()["history"]) == 6
    assert "private" not in history.text and "manuscript text" not in history.text
    assert not client.get(URL + "studio").json()["history"]
    other = client.post("/api/projects", json={"title": "Other"}).json()["id"]
    assert not client.get(URL + other).json()["history"]
    assert client.put(URL + pid, json={"revision": 1}).status_code == 409


def test_competing_attempts_override_once_and_unknown_cost(client, project):
    pid = project["id"]
    configure(client, pid, [GRANT], [LIMIT, {"period": "month", "amount": 10000000}])
    barrier = Barrier(2)

    def send():
        try:
            with dp.attempt("openai", "text", project=pid):
                barrier.wait(timeout=10)
            return True
        except dp.Denied:
            barrier.wait(timeout=10)
            return False

    with ThreadPoolExecutor(2) as pool:
        assert sum(pool.map(lambda _: send(), range(2))) == 1
    view = client.get(URL + pid).json()
    assert view["spent"] == [1500000, 1500000]
    denied = next(r for r in view["history"] if r["status"] == "denied")
    assert all(r["detail"]["cost"] is None for r in view["history"])
    configure(client, pid, [GRANT], [LIMIT], revision=1, override=denied["id"])
    with dp.attempt("openai", "text", project=pid):
        pass
    with pytest.raises(dp.Denied, match="Budget"), dp.attempt("openai", "text", project=pid):
        pytest.fail("double override")
    assert client.get(URL + pid).json()["spent"] == [3000000]


def test_retry_rechecks_price_and_permissions(client, project, monkeypatch):
    pid = project["id"]
    grant = dict(GRANT, model="m", fixed=0, input_rate=1000000, output_rate=2000000)
    limits = [dict(LIMIT, period="week", task="draft", mode="interactive", agent="writer")]
    configure(client, pid, [grant], limits)
    agent = Agent(id="writer", project_id=pid, name="test", role="scribe", provider="openai")
    calls = []

    def respond(**kw):
        calls.append(kw)
        if len(calls) == 1:
            raise TimeoutError()
        adapter.last_usage = {"input": 4, "output": 5}
        return "text"

    adapter = SimpleNamespace(provider_name="openai", max_tokens=100, model="m", complete=respond)
    monkeypatch.setattr(llm, "client_for", lambda *a: adapter)
    monkeypatch.setattr(llm_client, "LLM_RETRY_DELAYS", (0,))
    with Session(engine()) as s:
        assert llm.complete(s, "x", "y", agent=agent, task="draft")[0] == "text"
    view = client.get(URL + pid).json()
    assert view["spent"] == [330 + 14]
    assert {r["status"] for r in view["history"]} == {"completed", "interrupted"}
    assert len(calls) == 2
    with (
        pytest.raises(dp.Denied, match="limit"),
        dp.attempt("openai", "text", project=pid, model="m", task="check", agent="writer"),
    ):
        pytest.fail("unbudgeted task")


def test_subscription_local_and_studio_isolation(client, project):
    pid = project["id"]
    grant = {"provider": "codex_cli", "operation": "test", "billing": "subscription"}
    configure(client, "studio", [grant])
    with dp.attempt("codex_cli", "test", manuscript=False, source=False):
        pass
    row = client.get(URL + "studio").json()["history"][0]["detail"]
    assert row["cost"] is None and row["billing"] == "subscription"
    configure(client, pid, [dict(GRANT, provider="ollama", billing="local")])
    with dp.attempt("ollama", "text", project=pid, base="http://localhost:11434"):
        pass
    assert client.get(URL + pid).json()["history"][0]["detail"]["cost"] == 0
    with pytest.raises(dp.Denied, match="Local"), dp.attempt("ollama", "text", project=pid, base="https://remote.invalid"):
        pytest.fail("external local route")
    for op in ("web", "embedding", "audio", "image"):
        with pytest.raises(dp.Denied), dp.attempt("ollama", op, project=pid):
            pytest.fail("inherited text grant")
    for bad in (dict(GRANT, billing="subscription"), dict(GRANT, fixed=0)):
        assert client.put(URL + pid, json={"revision": 1, "grants": [bad]}).status_code == 422


def test_denied_media_import_never_fetches(client, project, monkeypatch):
    from server.publish import media
    monkeypatch.setattr(media, "fetch_url", lambda *_: pytest.fail("unexpected network"))
    r = client.post("/api/projects/" + project["id"] + "/media/import", json={"url": "https://example.org/a.png"})
    assert r.status_code == 403


def test_handoff_reserves_separately_and_omits_plot_notes(client, project, monkeypatch):
    from server.agents import runtime
    from server.models import PlotThread, Project

    pid = project["id"]
    path = "/api/projects/" + pid
    monkeypatch.setattr(runtime, "SYNC", True)
    cast = {a["role"]: a["id"] for a in client.get(path + "/agents").json()}
    client.patch(path + "/agents/" + cast["scribe"], json={"autonomy": "autopilot"}).raise_for_status()
    client.post(path + "/chapters", json={"title": "First"}).raise_for_status()
    thread = client.get(path + "/chapters/1/thread").json()["id"]
    with Session(engine()) as s:
        s.get(Project, pid).bible = {"private_notes": "strictly private bible"}
        s.add(PlotThread(project_id=pid, name="Mystery", notes="strictly private"))
        s.commit()
    configure(client, pid, [dict(GRANT, background=True)], [LIMIT])
    seen = []

    def stream(**kw):
        seen.append(kw["user"])
        yield "Review.\nHANDOFF @Scribe: sketch the reversal scene in a paragraph"

    fake = SimpleNamespace(provider_name="openai", model="m", complete_stream=stream)
    monkeypatch.setattr(llm, "client_for", lambda *args: fake)
    client.post(path + "/threads/" + thread + "/messages", json={"body": "@Architect inspect"}).raise_for_status()
    rows = client.get(URL + pid).json()["history"]
    assert len(seen) == 1 and "strictly private" not in seen[0]
    assert len(rows) == 2 and len({r["detail"]["run"] for r in rows}) == 2
    assert {r["detail"]["agent"]: r["status"] for r in rows} == {
        cast["architect"]: "completed", cast["scribe"]: "denied",
    }


def test_embedding_denied_without_disabling_later_authorized_calls(client, project, monkeypatch):
    import io

    from server.agents import memory

    pid = project["id"]
    monkeypatch.delenv("NOVEL_OS_NO_EMBED", raising=False)
    monkeypatch.setattr(memory, "_embed_disabled", False)
    calls = []

    def respond(req, **kw):
        calls.append(req.full_url)
        return io.BytesIO(b'{"embeddings":[[1.0]]}')

    client.post("/api/settings/connections", json={"provider": "ollama", "base_url": "http://localhost:11434",
                                                   "is_default": True}).raise_for_status()
    monkeypatch.setattr(memory.urllib.request, "urlopen", respond)
    with Session(engine()) as s:
        assert memory._embed(s, "private", pid) is None
        assert not calls
        configure(client, pid, [dict(GRANT, provider="ollama", operation="embedding", background=True, billing="local")])
        assert memory._embed(s, "authorized", pid) == [1.0]
    assert len(calls) == 1


def test_revoke_between_lookup_and_dispatch(client, project, monkeypatch, caplog):
    pid = project["id"]
    configure(client, pid, [GRANT], [LIMIT])
    marker = "private-lantern-473"
    root = "/api/projects/" + pid
    client.post(root + "/memory", json={"content": marker}).raise_for_status()
    query = {"query": "lantern", "mode": "lexical"}
    path = "/retrieval/search"
    answer = client.post(root + path, json=query).json()
    assert answer["hits"][0]["text"] == marker
    other = client.post("/api/projects", json={"title": "Separate"}).json()["id"]
    for url, body in [(root, {**query, "branch": "parallel"}), ("/api/projects/" + other, query)]:
        result = client.post(url + path, json=body)
        result.raise_for_status()
        assert marker not in result.text
    configure(client, pid, [], revision=1)
    sent = []
    adapter = SimpleNamespace(provider_name="openai", model="m", complete=lambda **kw: sent.append(kw))
    agent = Agent(project_id=pid, name="test", role="scribe")
    with pytest.raises(dp.Denied):
        llm.request_text(adapter, None, "outline", answer["hits"][0]["text"], agent=agent)
    ledger = client.get(URL + pid)
    assert ledger.json()["history"][0]["status"] == "denied"
    assert not sent and marker not in ledger.text and marker not in caplog.text


def test_revoke_during_retry_backoff(client, project, monkeypatch):
    pid = project["id"]
    configure(client, pid, [GRANT], [LIMIT])
    sent = []

    def respond(**kw):
        sent.append(True)
        configure(client, pid, [], revision=1)
        raise TimeoutError()

    adapter = SimpleNamespace(provider_name="openai", model="m", complete=respond)
    monkeypatch.setattr(llm_client, "LLM_RETRY_DELAYS", (0,))
    agent = Agent(project_id=pid, name="test", role="scribe")
    with pytest.raises(dp.Denied):
        llm.request_text(adapter, None, "a", "b", agent=agent)
    assert len(sent) == 1
    assert {r["status"] for r in client.get(URL + pid).json()["history"]} == {"interrupted", "denied"}
