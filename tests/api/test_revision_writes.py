"""Conflict, delayed-reply and recovery invariants on the disposable API fixture."""

from datetime import timedelta

from sqlmodel import Session

from server.db import engine
from server.models import Chapter
from server.models.base import now


def guard(chapter, operation):
    return {"chapter_id": chapter["id"], "expected_revision": chapter["revision"], "operation_id": operation}


def test_save_replay_reorder_and_rich_restore(client, project):
    p = f"/api/projects/{project['id']}"
    chapters = p + "/chapters"
    url = chapters + "/1"
    a = client.post(chapters, json={"title": "A"}).json()
    b = client.post(chapters, json={"title": "B"}).json()
    doc = {"type": "doc", "content": [{"type": "paragraph", "attrs": {"blockId": "scene"},
                                       "content": [{"type": "text", "text": "雪🌲"}]}]}
    data = {**guard(a, "first"), "text": "雪🌲", "doc": doc}
    first = client.patch(url, json=data).json()
    assert first["revision"] == 1
    assert client.patch(url, json=data).json() == first
    assert client.patch(url, json={**data, "text": "different"}).status_code == 409
    snapshots = url + "/versions"
    assert client.post(snapshots, json=guard(a, "stale")).status_code == 409
    snap = client.post(snapshots, json=guard(first, "snapshot")).json()
    assert client.post(snapshots, json=guard(first, "snapshot")).json()["id"] == snap["id"]
    assert len(client.get(snapshots).json()) == 1
    second = client.patch(url, json={**guard(first, "format"), "doc": {}}).json()
    assert client.patch(url, json={**guard(first, "other"), "text": "lost"}).status_code == 409
    restore = p + "/versions/" + snap["id"] + "/restore"
    assert client.post(restore, json=guard(first, "restore")).status_code == 409
    restored = client.post(restore, json=guard(second, "restore")).json()
    assert restored["doc"] == doc and restored["revision"] == 3
    assert client.post(restore, json=guard(second, "restore")).json()["revision"] == 3
    assert client.post(chapters + "/reorder", json={"order": [b["id"], a["id"]]}).is_success
    assert client.patch(url, json={**guard(restored, "late"), "text": "wrong"}).status_code == 409
    assert client.get(url).json()["title"] == "B"


def test_timed_history_and_explicit_recovery(client, project):
    chapters = f"/api/projects/{project['id']}/chapters"
    url = chapters + "/1"
    a = client.post(chapters, json={"title": "One"}).json()
    current = client.patch(url, json={**guard(a, "1"), "text": "original"}).json()
    with Session(engine()) as session:
        chapter = session.get(Chapter, a["id"])
        chapter.recovery_at = now() - timedelta(minutes=6)
        session.commit()
    current = client.patch(url, json={**guard(current, "2"), "text": "server"}).json()
    local = {**guard(current, "3"), "preserve_previous": True, "text": "local"}
    for _ in range(2):
        assert client.patch(url, json=local).json()["text"] == "local"
    history = client.get(url + "/versions").json()
    assert sorted((v["note"], v["text"]) for v in history) == [
        ("Before resolving conflict", "server"), ("Timed recovery", "server")
    ]


def test_room_assignments_and_stale_agent_submission(client, project):
    p = f"/api/projects/{project['id']}"
    url = p + "/chapters/1"
    a = client.post(p + "/chapters", json={"title": "One"}).json()
    current = client.patch(url, json={**guard(a, "save"), "text": "new prose"}).json()
    row, = client.get(p + "/room/chapters").json()
    assert row["id"] == current["id"] and row["revision"] == current["revision"]
    assert "text" not in row and "doc" not in row
    assert client.post(url + "/tasks/draft", json={**guard(a, "draft"), "task": "draft"}).status_code == 409
    assert client.post(url + "/pipeline", json=guard(a, "pipeline")).status_code == 409
    assert client.put(url + "/assignee", json={**guard(a, "assign"), "agent_id": None}).status_code == 409
    assert client.get(url).json() == current
