"""T06: reviews produce evidence, only separately authorized commands change the book."""

import pytest
from sqlmodel import Session, select

from server import jobs, llm
from server.agents import runtime
from server.db import engine
from server.models import Chapter, ChapterVersion, Memory, Message, Run
from server.services import guardian_evidence, review_policy

PASS = """[CONTINUITY_REPORT]
Chapter: 1
Status: PASS
Critical_Issues: [None]
Warnings: [None]
[/CONTINUITY_REPORT]"""
UPDATE = """[CONTINUITY_STATE_UPDATE]
New_Facts_Established:
- The river vanished.
[/CONTINUITY_STATE_UPDATE]"""
DRAFT = """The river rose.
[SCRIBE_STATE_UPDATE]
New_Information_Revealed:
- It flooded.
[/SCRIBE_STATE_UPDATE]"""


@pytest.fixture
def book(client, project, monkeypatch):
    monkeypatch.setattr(runtime, "SYNC", True)
    monkeypatch.setenv("NOVEL_OS_NO_EMBED", "1")
    monkeypatch.setattr(llm, "complete_streaming", lambda *a, **kw: pytest.fail("review leaked a stream"))
    pid = project["id"]
    with Session(engine()) as s:
        s.add(Chapter(project_id=pid, number=1, title="River", text="It rained.", word_count=2, status="drafted"))
        s.commit()
    return f"/api/projects/{pid}"


def reply(monkeypatch, raw):
    monkeypatch.setattr(llm, "complete", lambda *a, **kw: (raw, llm.Route("fake", "test"), "test"))


def run(client, book, task="check"):
    result = client.post(f"{book}/chapters/1/tasks/{task}")
    assert result.status_code == 202
    return client.get(f"{book}/runs/{result.json()['id']}").json()


def agent_url(client, book, role):
    agent = next(a for a in client.get(book + "/agents").json() if a["role"] == role)
    return book + "/agents/" + agent["id"]


@pytest.mark.parametrize("raw", ["", "PASS", PASS[:-4], PASS * 2, PASS.replace("1", "2"),
                                 PASS.replace("PASS", "FAIL"), PASS.replace("Warnings: [None]", ""),
                                 PASS.replace("Warnings: [None]", "Warnings: broken")])
def test_incomplete_is_never_clean(raw):
    assert review_policy.verdict(raw, 1) == ("INCOMPLETE", [])


def test_malformed_repeated_and_valid_checks_are_read_only(client, book, monkeypatch):
    before = client.get(book + "/chapters/1").json()
    for raw, expected in [(UPDATE, "INCOMPLETE"), (UPDATE, "INCOMPLETE"), (PASS + UPDATE, "PASS")]:
        reply(monkeypatch, raw)
        result = run(client, book)
        assert result["output"]["status"] == expected
        assert "vanished" not in str(result)
        stage = client.get(book + "/chapters/1/agent-status").json()["stages"][-1]
        assert stage["review"] == expected
    assert client.get(book + "/chapters/1").json() == before
    with Session(engine()) as s:
        assert not s.exec(select(Memory)).all()
        assert not s.exec(select(ChapterVersion)).all()
        assert sum("clean" in m.body for m in s.exec(select(Message))) == 1


@pytest.mark.parametrize("cancel", [False, True])
def test_incomplete_keeps_real_deterministic_issue(client, book, monkeypatch, cancel):
    with Session(engine()) as s:
        ch = s.exec(select(Chapter)).one()
        ch.status = "planned"
        s.commit()

    def fail(s, *a, **kw):
        if cancel:
            jobs.request_cancel(s.exec(select(Run)).one().id)
            return PASS, llm.Route("fake", "test"), "test"
        raise RuntimeError("secret provider payload")

    monkeypatch.setattr(llm, "complete", fail)
    r = run(client, book)
    assert r["status"] == ("cancelled" if cancel else "done")
    assert r["output"]["status"] == "INCOMPLETE"
    assert r["output"]["coverage"]["model"] == ("cancelled" if cancel else "failed")
    assert r["output"]["evidence"][0]["kind"] == "status_drift"
    assert "secret provider" not in str(r)
    with Session(engine()) as s:
        assert not s.exec(select(Memory)).all()
        assert s.exec(select(Chapter)).one().text == "It rained."


def test_draft_consent_is_not_story_consent(client, book, monkeypatch):
    url = agent_url(client, book, "scribe")
    for category in ("rulings", "publication", "check"):
        assert client.patch(url, json={"grants": {category: "auto"}}).status_code == 422
    client.patch(url, json={"autonomy": "autopilot", "grants": {"draft": "auto"}})
    reply(monkeypatch, DRAFT)
    assert run(client, book, "draft")["output"]["applied"]
    with Session(engine()) as s:
        assert not s.exec(select(Memory).where(Memory.kind == "fact")).all()
        card = s.exec(select(Message).where(Message.intent == "proposal")).one()
        path = f"{book}/threads/{card.thread_id}/messages/{card.id}/actions/save_facts"
    assert client.post(path).status_code == 200
    assert client.post(path).status_code == 409
    with Session(engine()) as s:
        assert s.exec(select(Memory).where(Memory.kind == "fact")).one().content == "It flooded."


def test_feedback_and_proposals_override_autopilot(client, book, monkeypatch):
    url = agent_url(client, book, "editor")
    grants = {"edit": "feedback", "revise": "propose", "handoff": "feedback"}
    assert client.patch(url, json={"autonomy": "autopilot", "grants": grants}).status_code == 200
    reply(monkeypatch, "Consider a more specific verb.")
    assert run(client, book, "edit")["output"]["feedback"]
    with Session(engine()) as s:
        assert not s.exec(select(ChapterVersion)).all()
    reply(monkeypatch, "[REVISED_CHAPTER]It poured.[/REVISED_CHAPTER]")
    assert not run(client, book, "revise")["output"]["applied"]
    with Session(engine()) as s:
        assert s.exec(select(Chapter)).one().text == "It rained."
        assert s.exec(select(ChapterVersion)).one().text == "It poured."


def test_stale_review_cannot_create_a_ruling(client, book, monkeypatch):
    reply(monkeypatch, PASS.replace("PASS", "WARNING").replace("Warnings: [None]", "Warnings: Double rain"))
    run(client, book)
    st = client.get(book + "/chapters/1/agent-status").json()
    client.patch(book + "/chapters/1", json={"text": "Clear sky."})
    path = f"{book}/threads/{st['thread_id']}/messages/{st['objection']['id']}/actions/intentional"
    assert client.post(path).status_code == 409
    with Session(engine()) as s:
        assert not s.exec(select(Memory)).all()


def test_broken_evidence_pass_cannot_report_success(book, monkeypatch):
    reply(monkeypatch, "malformed")
    with Session(engine()) as s:
        result = guardian_evidence.run_check(s, book.split("/")[-1])
        assert result["status"] == "INCOMPLETE"
        assert result["coverage"]["missing_chapters"] == [1]


def test_protected_owner_can_review_revoke_and_reject_stale_approval(client, book):
    with Session(engine()) as s:
        ch = s.exec(select(Chapter)).one()
        ch.status = "planned"
        s.commit()
    client.post(book + "/access/protect").raise_for_status()
    url = book + "/continuity"
    report = client.get(url).json()
    assert report["coverage"]["model"] == "not_run"
    finding = report["findings"][0]
    approve = url + "/exemptions"
    assert client.post(approve, json={"key": finding["key"]}).status_code == 409
    assert client.post(approve, json=finding).status_code == 201
    assert client.post(approve, json=finding).status_code == 201
    with Session(engine()) as s:
        assert s.exec(select(Memory)).one().kind == "decision"
    client.delete(approve + "/" + finding["key"]).raise_for_status()
    with Session(engine()) as s:
        assert not s.exec(select(Memory)).all()
    assert client.post(approve, json=finding).status_code == 409


def test_fix_requests_proposal_even_on_autopilot(client, book, monkeypatch):
    editor = agent_url(client, book, "editor")
    client.patch(editor, json={"autonomy": "autopilot"})
    reply(monkeypatch, PASS.replace("PASS", "WARNING").replace("Warnings: [None]", "Warnings: Rain"))
    run(client, book)
    st = client.get(book + "/chapters/1/agent-status").json()
    reply(monkeypatch, "[REVISED_CHAPTER]It poured.[/REVISED_CHAPTER]")
    path = f"{book}/threads/{st['thread_id']}/messages/{st['objection']['id']}/actions/fix"
    client.post(path).raise_for_status()
    assert client.post(path).status_code == 409
    with Session(engine()) as s:
        assert s.exec(select(Chapter)).one().text == "It rained."
        assert s.exec(select(ChapterVersion)).one().text == "It poured."


def test_malformed_edit_never_overwrites_prose(client, book, monkeypatch):
    editor = agent_url(client, book, "editor")
    client.patch(editor, json={"grants": {"edit": "auto"}})
    reply(monkeypatch, "[REVISED_CHAPTER]Truncated")
    assert run(client, book, "edit")["status"] == "failed"
    with Session(engine()) as s:
        assert s.exec(select(Chapter)).one().text == "It rained."
        assert not s.exec(select(ChapterVersion)).all()


def test_handoff_grant_is_separate_from_edit_grant(client, book):
    editor = agent_url(client, book, "editor")
    client.patch(editor, json={"autonomy": "autopilot", "grants": {"edit": "auto", "handoff": "propose"}})
    pid = book.split("/")[-1]
    with Session(engine()) as s:
        agents = {a.role: a for a in runtime.ensure_cast(s, pid)}
        thread = runtime.chapter_thread(s, pid, 1)
        followups = []
        runtime._handoff(s, pid, thread.id, agents["scribe"], agents["editor"], "Edit chapter", 1,
                         0, None, followups)
        assert not followups
        message = s.exec(select(Message)).one()
        assert [a["action"] for a in message.actions] == ["run", "dismiss"]
