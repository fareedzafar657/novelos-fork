"""One revision across writing modes, without durable scratch prose or implicit edits."""

import json
import threading
import time

import pytest
from sqlmodel import Session, select
from test_release_policy import ok

from server import llm
from server.db import engine
from server.models import ChapterVersion, Message, Run, StoryRecord

TEXT = "Keep me. Edit me."
SECRET = "Glass Flight 3721"


@pytest.fixture
def book(client, project, monkeypatch):
    root = "/api/projects/" + project["id"]
    ch = ok(client.post(root + "/chapters", json={"text": TEXT, "beats": ["A turn at dawn"]}))
    calls = []

    def answer(s, system, user, **kw):
        calls.append(user)
        kw["on_text"](SECRET)
        return SECRET, None, "offline"

    monkeypatch.setattr(llm, "complete_streaming", answer)
    return root + "/chapters/1/writing", ch, calls


def command(ch, mode="revision", **kw):
    return {"chapter_id": ch["id"], "revision": ch["revision"], "mode": mode,
            "scope": "selection", "target": {"start": 9, "end": len(TEXT)}, **kw}


def request(client, path, data):
    token = ok(client.post(path + "/start", json=data))
    return {"key": token["key"]}


def wait(client, path, key):
    for _ in range(300):
        result = ok(client.post(path + "/result", json=key))
        if result["status"] not in ("running", "queued"):
            assert result["status"] == "done", result
            return result
        time.sleep(0.04)
    pytest.fail("Writing preview timed out")


def test_modes_and_protected_revision(client, book):
    path, ch, calls = book
    lock = {"start": 0, "end": 8}
    for mode in ("manual", "copilot", "collaborative", "director", "revision", "brainstorming"):
        response = client.post(path + "/enter", json={"mode": mode, "chapter_id": ch["id"]})
        assert ok(response)["mode"] == mode
    assert not calls
    assert client.post(path + "/start", json=command(ch, "manual")).status_code == 403
    assert client.post(path + "/start", json=command(ch, "copilot")).status_code == 422
    assert client.post(path + "/start", json=command(ch, protected={"start": 8, "end": 13})).status_code == 409
    key = request(client, path, command(ch, protected=lock))
    assert wait(client, path, key)["writable"]
    assert "Target:\nEdit me." in calls[-1]
    assert ok(client.get(path[:-8]))["text"] == TEXT
    saved = ok(client.post(path + "/accept", json=key))
    assert saved["revision"] == ch["revision"] + 1 and saved["text"] == "Keep me. " + SECRET
    assert client.post(path + "/accept", json=key).status_code == 404
    assert client.post(path + "/start", json=command(ch)).status_code == 409
    with Session(engine()) as s:
        versions = s.exec(select(ChapterVersion)).all()
        assert any(v.text == TEXT for v in versions)
        assert any(v.text == saved["text"] and v.produced_by.startswith("agent:") for v in versions)


def test_rich_protected_block_survives(client, book):
    path, ch, _ = book
    earlier = {"type": "paragraph", "attrs": {"blockId": "keep"},
               "content": [{"type": "text", "text": "Keep", "marks": [{"type": "bold"}]}]}
    later = {"type": "paragraph", "attrs": {"blockId": "edit"},
             "content": [{"type": "text", "text": "Edit me."}]}
    ch = ok(client.patch(path[:-8], json={"chapter_id": ch["id"], "expected_revision": ch["revision"],
            "operation_id": "rich-protected-test", "text": "**Keep**\n\nEdit me.",
            "doc": {"type": "doc", "content": [earlier, later]}}))
    unsafe = request(client, path, command(ch, target={"start": 2, "end": 6}))
    wait(client, path, unsafe)
    assert client.post(path + "/accept", json=unsafe).status_code == 409
    ok(client.post(path + "/discard", json=unsafe))
    assert ok(client.get(path[:-8]))["doc"] == ch["doc"]
    key = request(client, path, command(ch, protected={"start": 0, "end": 8}, target={"start": 10, "end": 18}))
    wait(client, path, key)
    saved = ok(client.post(path + "/accept", json=key))
    assert saved["doc"]["content"][0] == earlier
    assert saved["doc"]["content"][1]["attrs"] == later["attrs"]
    assert saved["text"] == "**Keep**\n\n" + SECRET


def test_temporary_and_collaboration(client, book):
    path, ch, calls = book
    for mode in ("brainstorming", "collaborative"):
        key = request(client, path, command(ch, mode, instruction=SECRET))
        preview = wait(client, path, key)
        assert preview["text"] == SECRET and not preview["writable"]
        assert client.post(path + "/accept", json=key).status_code == 403
        ok(client.post(path + "/discard", json=key))
        assert client.post(path + "/result", json=key).status_code == 404
    url = path.split("/chapters/")[0]
    assert not ok(client.post(url + "/retrieval/search", json={"query": SECRET, "mode": "lexical"}))["hits"]
    with Session(engine()) as s:
        for table in (StoryRecord, Message, ChapterVersion):
            assert not s.exec(select(table)).all()
        for run in s.exec(select(Run)):
            assert SECRET not in json.dumps(run.model_dump(mode="json"))
    key = request(client, path, command(ch, "collaborative", rewrite=True, discussion="Make the scene quiet"))
    assert wait(client, path, key)["writable"] and "Make the scene quiet" in calls[-1]
    ok(client.post(path + "/discard", json=key))


def test_director_and_revoked_permissions(client, book):
    path, ch, calls = book
    url = path.split("/chapters/")[0]
    agent = next(a for a in ok(client.get(url + "/agents")) if a["role"] == "scribe")
    data = command(ch, "director", scope="chapter", target={"start": 0, "end": len(TEXT)})
    key = request(client, path, data)
    assert wait(client, path, key)["writable"] and "A turn at dawn" in calls[-1]
    status = client.post(path + "/status", json=key)
    assert ok(status) == {"current": True} and status.headers["cache-control"] == "no-store"
    ok(client.patch(url + "/agents/" + agent["id"], json={"grants": {"draft": "feedback"}}))
    assert client.post(path + "/status", json=key).status_code == 403
    assert client.post(path + "/accept", json=key).status_code == 403
    assert client.post(path + "/start", json=data).status_code == 403
    ok(client.post(path + "/discard", json=key))
    assert ok(client.get(path[:-8]))["text"] == TEXT
    ok(client.post(url + "/access/protect"))
    for mode in ("manual", "copilot", "revision", "brainstorming"):
        response = client.post(path + "/enter", json={"mode": mode, "chapter_id": ch["id"]})
        assert response.status_code == (200 if mode == "manual" else 403)


def test_cancel_cursor_and_stale_approval(client, book, monkeypatch):
    path, ch, _ = book
    entered, resume = threading.Event(), threading.Event()

    def blocked(s, system, user, **kw):
        assert "Left context:\nKeep me." in user
        entered.set()
        resume.wait(10)
        kw["on_text"](" testing")
        return " testing", None, "offline"

    monkeypatch.setattr(llm, "complete_streaming", blocked)
    data = command(ch, "copilot", scope="cursor", target={"start": 8, "end": 8})
    key = request(client, path, data)
    try:
        assert entered.wait(8)
        ok(client.post(path + "/discard", json=key))
    finally:
        resume.set()
    assert client.post(path + "/accept", json=key).status_code == 404
    assert ok(client.get(path[:-8]))["text"] == TEXT
    second = request(client, path, data)
    wait(client, path, second)
    ok(client.patch(path[:-8], json={"text": "New manual draft."}))
    assert client.post(path + "/accept", json=second).status_code == 409
    assert ok(client.get(path[:-8]))["text"] == "New manual draft."
    ok(client.post(path + "/discard", json=second))
