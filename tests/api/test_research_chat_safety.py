"""Synthetic writers' room checks. Unverified model text must stay outside canon review."""

import pytest
from sqlmodel import Session
from test_agents import fake_llm
from test_cited_answers import authorize, managed
from test_finding_scope import ask
from test_release_policy import approve, link, publish, setup, submit
from test_universe_membership import change

from server import llm
from server.agents import runtime
from server.db import engine
from server.models import Run


@pytest.fixture
def room(client, project, monkeypatch):
    monkeypatch.setattr(runtime, "SYNC", True)
    monkeypatch.setenv("NOVEL_OS_NO_EMBED", "1")
    template = {"name": "Moorland", "format_version": 1, "aliases": []}
    universe = client.post("/api/universes", json=template).json()
    change(client, project, universe["id"])
    pid = project["id"]
    tid = client.get(f"/api/projects/{pid}/chapters/1/thread").json()["id"]
    return pid, tid, f"/api/projects/{pid}/threads/{tid}/messages"


def test_review_precedes_all_mentioned_agents(client, room, monkeypatch):
    _, _, url = room
    monkeypatch.setattr(runtime, "run_task", lambda *a, **kw: pytest.fail("unchecked dispatch"))
    for message, query in [
        ("@Researcher name the mayor of Plum Ford", "name the mayor of Plum Ford"),
        ("@Editor @Researcher Who owns Marsh Chapel? Cite evidence.", "Who owns Marsh Chapel? Cite evidence."),
        ("@Researcher canon: Gatehouse keeper @Scribe", "Gatehouse keeper"),
        ("@Researcher 灯台の管理人を教えて", "灯台の管理人を教えて"),
        ("@Researcher @Scribe general: invent a founder", "general: invent a founder"),
    ]:
        result = client.post(url, json={"body": message}).json()
        assert result["runs"] == [] and result["evidence_query"] == query
    assert all(m["sender"] == "author" for m in client.get(url).json())


def test_general_reply_is_labelled_and_cannot_seed_other_agents(client, room, monkeypatch):
    _, tid, url = room
    calls = fake_llm(monkeypatch, "Seven quartz docks.\nHANDOFF @Editor: repeat the claim")
    deltas = []

    def observe(project, event, data=None):
        if event == "message.delta":
            deltas.append(data["body"])

    monkeypatch.setattr(runtime.events, "publish", observe)
    result = client.post(url, json={"body": "@Researcher general: brainstorm harbor imagery"}).json()
    assert len(result["runs"]) == len(calls) == 1
    assert deltas and all(text.startswith(runtime.UNVERIFIED) for text in deltas)
    messages = client.get(url).json()
    assert len(messages) == 2
    reply = next(m for m in messages if m["sender"] != "author")
    assert reply["intent"] == "unverified"
    assert reply["body"] == runtime.UNVERIFIED + "Seven quartz docks."
    with Session(engine()) as s:
        assert "quartz" not in runtime.transcript(s, tid)
        assert s.get(Run, result["runs"][0]).status == "done"


def test_interrupted_general_reply_stays_unverified(client, room, monkeypatch):
    _, tid, url = room

    def interrupted(*args, on_text, **kwargs):
        on_text("A hypothetical tidal bridge")
        raise RuntimeError("Synthetic disconnect")

    monkeypatch.setattr(llm, "complete_streaming", interrupted)
    client.post(url, json={"body": "@Researcher general: imagine a shoreline crossing"}).raise_for_status()
    reply = next(m for m in client.get(url).json() if m["sender"] != "author")
    assert reply["body"] == runtime.UNVERIFIED + "A hypothetical tidal bridge\n\n(stopped)"
    with Session(engine()) as s:
        assert "tidal bridge" not in runtime.transcript(s, tid)


def test_linked_runs_without_author_opt_in_never_stream(client, room, monkeypatch):
    pid, tid, url = room
    monkeypatch.setattr(llm, "complete_streaming", lambda *a, **kw: pytest.fail("unsafe stream"))
    with Session(engine()) as s:
        researcher = next(a.id for a in runtime.ensure_cast(s, pid) if a.role == "researcher")
    for hops, instruction in [(0, "What did the reef guild promise"), (1, "general: supply a missing date")]:
        runtime.run_task(pid, researcher, "chat", instruction=instruction, thread_id=tid, hops=hops)
    messages = client.get(url).json()
    assert len(messages) == 2 and all("check the evidence" in m["body"] for m in messages)


def test_unchecked_prose_cannot_replace_cited_answer(client, monkeypatch):
    library, root = setup(client)
    receipt = managed(client, root, "Winter register")
    fact = submit(client, library, receipt, subject="Slate Chamber", attribute="opening",
                  value="at dawn on market days only")
    approve(client, library, fact)
    path = link(client, "District", publish(client, library))
    fabricated = "Slate Chamber opens daily because of a royal decree [1]."
    authorize(client, path, monkeypatch, lambda **kw: fabricated)
    pid = path.split("/")[-2]
    tid = client.get(f"/api/projects/{pid}/chapters/1/thread").json()["id"]
    room_url = f"/api/projects/{pid}/threads/{tid}/messages"
    result = client.post(room_url, json={"body": "@Researcher When does Slate Chamber open"}).json()
    assert result["runs"] == []
    query = result["evidence_query"]
    pack = ask(client, path, query)
    request = {"inquiry": {"query": query}, "confirmation": pack["generation"]["confirmation"]}
    response = client.post(path + "/answer", json=request)
    assert response.status_code == 422 and "royal decree" not in response.text
    assert "royal decree" not in client.get(room_url).text
    assert ask(client, path, query)["cited_answer"]["answer"] == "at dawn on market days only"
