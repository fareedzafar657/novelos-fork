"""Protection is opt-in. All records here belong to disposable, fictional books."""

import json

import anyio
import pytest
from sqlmodel import Session

from server import events, jobs, llm
from server.agents import context, memory, runtime
from server.db import engine
from server.models import Agent, Memory, Run
from server.services import access


class Book:
    def __init__(self, client, project):
        self.client, self.pid = client, project["id"]
        self.path = f"/api/projects/{self.pid}"
        self.url = self.path + "/access"
        self.aid = client.post(self.path + "/agents", json={"name": "North", "brief": "HIDDEN brief"}).json()["id"]
        self.who = ["reader", "narrator", "character:Mori", "agent:" + self.aid]
        self.rev = 0

    def protect(self):
        response = self.client.post(self.url + "/protect")
        assert response.is_success, response.text
        self.rev = response.json()["revision"]

    def memory(self, text, **fields):
        return self.client.post(self.path + "/memory", json={"content": text, **fields}).json()["id"]

    def scene(self, cid, time, position):
        response = self.client.put(self.url + "/scenes/" + cid, json={
            "revision": self.rev, "scene": {"time": time, "position": position, "viewpoint": "Mori"}})
        assert response.is_success, response.text
        self.rev = response.json()["revision"]

    def review(self, rid, kind="memory", revoke=False, **fields):
        path = self.url + "/records/" + kind
        item = next(x for x in self.client.get(path).json()["items"] if x["id"] == rid)
        grant = None if revoke else {"audiences": self.who, "operations": ["context"], **fields}
        response = self.client.put(path + "/" + rid, json={"revision": self.rev, "stamp": item["stamp"], "grant": grant})
        assert response.is_success, response.text
        self.rev = response.json()["revision"]

    def preview(self, **fields):
        return self.client.post(self.url + "/preview", json={"agent_id": self.aid, "revision": self.rev, **fields})


@pytest.fixture
def book(client, project):
    return Book(client, project)


def test_retirement_cannot_convert_private_memory_to_shared(client, book):
    private = book.memory("HIDDEN ruling", agent_id=book.aid, pinned=True)
    old = book.memory("HIDDEN legacy unassigned")
    book.protect()
    assert "HIDDEN" not in book.preview().text
    book.review(private)
    assert "HIDDEN ruling" in book.preview().text
    assert client.delete(book.path + "/agents/" + book.aid).status_code == 204
    assert book.preview().status_code == 409
    book.rev = client.get(book.url).json()["revision"]
    assert book.preview().status_code == 403
    assert client.get(book.path + "/memory?agent_id=shared").json() == []
    assert {x["id"] for x in client.get(book.path + "/memory").json()} == {old, private}
    assert all(not x["grant"] for x in client.get(book.url + "/records/memory").json()["items"])
    assert "HIDDEN" not in client.get(book.url).text


def test_flashback_and_reveal_are_independent_and_before_ranking(client, book, monkeypatch):
    first, second = [client.post(book.path + "/chapters", json={"title": name}).json()
                     for name in ("first", "second")]
    client.patch(book.path + "/chapters/1", json={"text": "HIDDEN previous prose"})
    tid = client.get(book.path + "/chapters/2/thread").json()["id"]
    for text in ["HIDDEN conversation", "public testimony"]:
        client.post(book.path + f"/threads/{tid}/messages", json={"body": text})
    book.protect()
    monkeypatch.setattr(memory, "_embed", lambda *_: pytest.fail("unapproved embedding"))
    book.review(book.memory("lamp rule", kind="decision"))
    book.review(book.memory("future receipt"), known_from=6)
    book.review(book.memory("later reveal"), reveal_at=7)
    book.review(book.memory("HIDDEN other POV"), audiences=["agent:" + book.aid, "reader", "narrator", "character:Ren"])
    book.review(first["id"], "chapter", known_from=10)
    messages = client.get(book.url + "/records/message").json()["items"]
    book.review(next(m["id"] for m in messages if m["label"] == "public testimony"), "message")
    assert book.preview(chapter=2).status_code == 409
    book.scene(second["id"], 2, 8)
    result = book.preview(chapter=2, thread_id=tid)
    assert result.is_success and "public testimony" in result.text and "lamp rule" in result.text
    assert "later reveal" in result.text and "future receipt" not in result.text and "HIDDEN" not in result.text
    book.scene(second["id"], 7, 2)
    result = book.preview(chapter=2)
    assert "later reveal" not in result.text and "future receipt" in result.text
    with Session(engine()) as s:
        agent = s.get(Agent, book.aid)
        pack = context.build(s, book.pid, agent, "draft", 2, transcript="HIDDEN raw history", task_spec="HIDDEN spec")
        assert "HIDDEN" not in pack.user + pack.system
        assert runtime.transcript(s, tid) == ""


@pytest.mark.parametrize("count", [23, 24, 25])
def test_applicable_rulings_are_never_ranked_away(book, count):
    book.protect()
    with Session(engine()) as s:
        p = access.policy(s, book.pid)
        rules = {}
        for i in range(count + 1):
            row = Memory(project_id=book.pid, kind="decision", content=f"rule-{i}!" if i < count else "SECRET" * 10000)
            s.add(row)
            rules["memory:" + row.id] = {**access.Grant(audiences=book.who if i < count else ["author"],
                                          operations=["context"]).model_dump(), "stamp": access.stamp(row)}
        p.rules = rules
        s.commit()
    response = book.preview()
    assert response.status_code == 200 and "SECRET" not in response.text
    for i in range(count):
        assert response.json()["system"].count(f"rule-{i}!") == 1


def test_overflow_stops_dependent_work_and_keeps_manual_edits(client, book, monkeypatch):
    book.protect()
    monkeypatch.setattr(llm, "complete", lambda *_a, **_kw: pytest.fail("provider called"))
    response = book.preview(instruction="private" * 10000)
    assert response.status_code == 409 and "private" not in response.text
    book.review(book.memory("large ruling" * 5000, pinned=True))
    response = book.preview()
    assert response.status_code == 409 and "large ruling" not in response.text
    assert client.post(book.path + "/agents/" + book.aid + "/run", json={"task": "chat"}).status_code == 403
    assert client.post(book.path + "/chapters", json={"title": "still writable"}).is_success
    assert client.patch(book.path + "/chapters/1", json={"text": "edited"}).is_success
    assert client.get(book.path + "/compile").status_code == 403
    assert client.get(book.path + "/backup").status_code == 403


def test_revocation_during_preview_and_stale_record(client, book, monkeypatch):
    book.protect()
    rid = book.memory("private copy")
    book.review(rid)
    original = context.build

    def revoke(*args, **kwargs):
        pack = original(*args, **kwargs)
        assert "private copy" in pack.user
        with Session(engine()) as other:
            p = access.policy(other, book.pid)
            access.lock(other, p, p.revision, advance=True)
            p.rules = {}
            other.commit()
        return pack

    with monkeypatch.context() as patch:
        patch.setattr(context, "build", revoke)
        response = book.preview()
        assert response.status_code == 409 and "private copy" not in response.text
    book.rev = client.get(book.url).json()["revision"]
    book.review(rid)
    client.patch(book.path + "/memory/" + rid, json={"content": "changed secret"})
    assert "changed secret" not in book.preview().text
    item = client.get(book.url + "/records/memory").json()["items"][0]
    assert item["changed"] and item["grant"] is None


def test_cross_book_scope_queue_and_event_replay(client, book):
    other = Book(client, client.post("/api/projects", json={"title": "Other"}).json())
    rid = other.memory("HIDDEN")
    book.protect()
    assert book.preview(agent_id=other.aid).status_code == 403
    assert client.put(book.url + "/records/memory/" + rid, json={
        "revision": 1, "grant": None, "stamp": "x"}).status_code == 404
    event = {"project_id": book.pid, "type": "message.delta", "data": {"body": "HIDDEN"}}
    assert all(events.for_delivery(event, who) is None for who in ("*", other.pid, book.pid))
    progress = {**event, "type": "run.updated", "data": {"status": "running", "error": "HIDDEN"}}
    assert events.for_delivery(progress, book.pid)["data"] == {"status": "running"}
    with Session(engine()) as s:
        job = Run(project_id=book.pid, task="chat", agent_id=book.aid)
        rid = job.id
        s.add(job)
        s.commit()
    jobs._execute(rid, book.pid, lambda _: pytest.fail("protected job executed"))
    with Session(engine()) as s:
        assert s.get(Run, rid).status == "failed"


def test_beta_reader_gets_only_explicitly_reviewed_current_chapter(client, book):
    chapter = client.post(book.path + "/chapters", json={"title": "Approved"}).json()
    client.post(book.path + "/chapters", json={"title": "HIDDEN"})
    rid = client.post(book.path + "/beta/rounds", json={"name": "HIDDEN", "chapters": [1, 2]}).json()["id"]
    token = client.post(book.path + f"/beta/rounds/{rid}/readers", json={"name": "Ada"}).json()["token"]
    url = "/api/read/" + token
    book.protect()
    assert client.get(url).status_code == 404
    book.scene(chapter["id"], 3, 3)
    book.review(chapter["id"], "chapter", audiences=["reader"], operations=["beta"])
    view = client.get(url)
    assert view.is_success and "Approved" in view.text and "HIDDEN" not in view.text
    assert client.post(url + "/progress", json={"chapter": 2, "percent": 50, "seconds": 10}).status_code == 400
    client.patch(book.path + "/chapters/1", json={"text": "unreviewed change"})
    assert client.get(url).status_code == 404


def test_mcp_requires_separate_tool_permission(client, book):
    from mcp.shared.memory import create_connected_server_and_client_session

    from server.mcp_server import build_server

    book.protect()
    book.memory("HIDDEN word")
    rid = book.memory("public word", source="HIDDEN source")
    book.review(rid, operations=["mcp"], audiences=["mcp"])

    async def check():
        async with create_connected_server_and_client_session(build_server()) as session:
            args = {"project_id": book.pid}
            assert (await session.call_tool("get_book", args)).isError
            assert (await session.call_tool("get_chapter", {**args, "number": 1})).isError
            result = await session.call_tool("recall_memory", {**args, "query": "word"})
            assert "public word" in str(result.content) and "HIDDEN" not in str(result.content)

    anyio.run(check)
    history = client.get(book.url).json()["history"]
    assert history[0]["operation"] == "mcp" and "HIDDEN" not in json.dumps(history)


def test_legacy_replies_and_run_metadata_cannot_replay_after_conversion(client, book):
    from server.models import Message

    path = book.path + "/chapters"
    client.post(path, json={"title": "One"})
    tid = client.get(path + "/1/thread").json()["id"]
    with Session(engine()) as s:
        run = Run(project_id=book.pid, agent_id=book.aid, chapter=1, task="check", status="done",
                  error="HIDDEN provider payload", output={"context": {"memories": 55, "codex": ["HIDDEN"]}})
        rid = run.id
        s.add(run)
        s.flush()
        s.add(Message(thread_id=tid, sender="agent:" + book.aid, body="HIDDEN answer", intent="objection", run_id=rid))
        s.commit()
    routes = ["/runs", "/runs/" + rid, "/chapters/1/agent-status", f"/threads/{tid}/messages"]
    for route in routes:
        assert "HIDDEN" in client.get(book.path + route).text
    book.protect()
    for route in routes:
        response = client.get(book.path + route)
        assert response.is_success and "HIDDEN" not in response.text
    assert client.get(book.path + "/runs/" + rid).json()["output"] == {}


def test_planning_grant_cannot_be_reused_for_prose_or_external_routes(client, book, monkeypatch):
    book.protect()
    rid = book.memory("future motive", source="private notebook")
    book.review(rid, audiences=["author", "agent:" + book.aid])
    assert "future motive" in book.preview(task="plan").text
    assert "future motive" not in book.preview(task="draft").text
    assert client.post(book.path + "/memory/recall", json={"agent_id": book.aid}).json() == []
    monkeypatch.setattr(llm, "resolve", lambda *_a, **_kw: pytest.fail("provider routing reached"))
    from fastapi import HTTPException

    with Session(engine()) as s:
        agent = s.get(Agent, book.aid)
        with pytest.raises(HTTPException) as blocked:
            llm.complete(s, "system", "private", agent=agent)
        assert blocked.value.status_code == 403
        with pytest.raises(HTTPException):
            llm.complete_streaming(s, "system", "private", agent=agent, on_text=lambda _: pytest.fail("streamed"))
    book.review(rid, revoke=True)
    assert "future motive" not in book.preview(task="plan").text


def test_stale_consent_and_disabling_an_agent_are_fail_closed(client, book):
    book.protect()
    rid = book.memory("Unreviewed")
    url = book.url + "/records/memory"
    old = client.get(url).json()["items"][0]
    client.patch(book.path + "/memory/" + rid, json={"content": "Edited"})
    stale = {"revision": book.rev, "stamp": old["stamp"],
             "grant": {"audiences": book.who, "operations": ["context"]}}
    assert client.put(url + "/" + rid, json=stale).status_code == 409
    book.review(rid)
    assert "Edited" in book.preview().text
    for enabled in (False, True):
        assert client.patch(book.path + "/agents/" + book.aid, json={"enabled": enabled}).is_success
    book.rev = client.get(book.url).json()["revision"]
    assert "Edited" not in book.preview().text
