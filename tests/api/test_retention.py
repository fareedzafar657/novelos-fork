"""Recovery is local, scoped and reversible. Only isolated test databases and files."""

from datetime import datetime, timedelta, timezone

from sqlmodel import Session, select

from server.config import settings
from server.db import engine
from server.models import (
    Agent,
    BetaReader,
    BetaRound,
    ChapterVersion,
    CodexEntry,
    DispatchAttempt,
    DispatchConfig,
    Media,
    Message,
    ProjectAccess,
    RetentionRecord,
    Thread,
)
from server.services import retention

BIN = "/api/recovery"


def single(client):
    response = client.get(BIN)
    assert response.headers["cache-control"] == "no-store"
    item, = response.json()["items"]
    return BIN + "/" + item["id"]


def test_restore_chapter_history_or_one_scene_after_renumber(client, project):
    base = "/api/projects/" + project["id"] + "/chapters"
    first = client.post(base, json={"title": "A", "text": "Before\n\n* * *\n\nAfter"}).json()
    later = client.post(base, json={"title": "B", "text": "Later"}).json()
    doc = {"type": "doc", "content": [{"type": "paragraph"}, {"type": "horizontalRule"},
                                      {"type": "paragraph", "attrs": {"id": "rich"}}]}
    client.patch(base + "/1", json={"doc": doc}).raise_for_status()
    snap = client.post(base + "/1/versions", json={"note": "Manual"}).json()
    client.delete(base + "/1").raise_for_status()
    client.patch(base + "/1", json={"text": "New work"}).raise_for_status()
    url = single(client)
    assert "Before" not in client.get(BIN).text
    assert client.get(url).json()["scenes"] == 2
    scene = client.post(url + "/restore", json={"scene": 1}).json()
    assert scene["number"] == 2 and scene["chapter_id"] != first["id"]
    got = client.get(base + "/2").json()
    assert got["text"] == "After" and got["doc"]["content"] == doc["content"][2:]
    restored = client.post(url + "/restore", json={}).json()
    assert restored["number"] == 3 and restored["chapter_id"] == first["id"]
    assert client.get(base + "/3").json()["doc"] == doc
    assert client.get(base + "/3/versions").json()[0]["id"] == snap["id"]
    assert client.get(base + "/1").json()["id"] == later["id"]
    assert client.get(base + "/1").json()["text"] == "New work"
    assert client.post(url + "/restore", json={}).status_code == 404


def test_scene_removed_by_edit_and_retention_boundary(client, project, monkeypatch):
    stamp = datetime(2026, 4, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(retention, "now", lambda: stamp)
    base = "/api/projects/" + project["id"] + "/chapters"
    client.post(base, json={"text": "A\n\n---\n\nB"}).raise_for_status()
    client.patch(base + "/1", json={"text": "B"}).raise_for_status()
    url = single(client)
    client.put(BIN + "/policy", json={"scene": 7}).raise_for_status()
    stamp += timedelta(days=7)
    assert client.get(url).json()["expired"]
    client.put(BIN + "/policy", json={"scene": 90}).raise_for_status()
    stamp += timedelta(days=82)
    assert not client.get(url).json()["expired"]
    stamp += timedelta(days=1)
    assert client.post(url + "/restore", json={"scene": 0}).status_code == 410
    assert client.get(url).json()["expired"]
    assert client.put(BIN + "/policy", json={"scene": 0}).status_code == 422


def test_automatic_expiry_preserves_manual_history_and_current_budget(client, project, monkeypatch):
    stamp = datetime(2026, 4, 1, tzinfo=timezone.utc)
    monkeypatch.setattr(retention, "now", lambda: stamp)
    monkeypatch.setattr("server.services.dispatch_policy.now", lambda: stamp)
    pid = project["id"]
    ch = client.post("/api/projects/" + pid + "/chapters", json={}).json()
    with Session(engine()) as s:
        for automatic in (False, True):
            s.add(ChapterVersion(chapter_id=ch["id"], note="Timed recovery", automatic=automatic, created_at=stamp))
        for status in ("reserved", "completed"):
            s.add(DispatchAttempt(scope=pid, status=status, created_at=stamp, detail={"held": 1}))
        s.commit()
    client.put(BIN + "/policy", json={"logs": 7}).raise_for_status()
    stamp += timedelta(days=29)
    previous = client.get(BIN + "/cleanup").json()
    assert not previous["snapshots"] and not previous["logs"]
    stamp += timedelta(days=1)
    preview = client.get(BIN + "/cleanup").json()
    assert preview["snapshots"] == preview["logs"] == 1
    assert client.post(BIN + "/cleanup", json=previous).status_code == 409
    client.post(BIN + "/cleanup", json=preview).raise_for_status()
    with Session(engine()) as s:
        assert not s.exec(select(ChapterVersion)).one().automatic
        assert s.exec(select(DispatchAttempt)).one().status == "reserved"


def test_project_restores_files_and_history_without_access(client, project):
    pid = project["id"]
    base = "/api/projects/" + pid
    client.post(base + "/chapters", json={"text": "Novel"}).raise_for_status()
    client.post(base + "/chapters/1/versions", json={}).raise_for_status()
    path = settings().media_dir / pid / "audio" / "sound.mp3"
    path.parent.mkdir(parents=True)
    path.write_bytes(b"audio")
    old = client.get(base + "/backup").content
    client.post(base + "/access/protect").raise_for_status()
    with Session(engine()) as s:
        p = s.exec(select(ProjectAccess)).one()
        p.rules = {"memory:removed": {"stamp": "private"}}
        s.add(DispatchConfig(scope=pid, rules={"grants": []}))
        a = Agent(project_id=pid, name="A", role="scribe", autonomy="autopilot")
        thread = Thread(project_id=pid)
        share = BetaRound(project_id=pid, name="Group")
        s.add_all([thread, share, a])
        s.flush()
        s.add(Message(thread_id=thread.id, sender="author", body="Keep this conversation"))
        s.add(BetaReader(round_id=share.id, name="Reader", token="old"))
        s.commit()
    client.delete(base).raise_for_status()
    assert not path.exists() and client.get(base).status_code == 404
    url = single(client)
    assert len(client.get(url).json()["exports"]) == 1
    assert client.post("/api/projects/restore", files={"file": ("old.zip", old)}).status_code == 400
    client.post(url + "/restore", json={}).raise_for_status()
    assert path.read_bytes() == b"audio"
    assert client.get(base + "/chapters/1").json()["text"] == "Novel"
    with Session(engine()) as s:
        assert not s.exec(select(ProjectAccess)).one().rules
        assert not s.get(DispatchConfig, pid)
        assert s.exec(select(Agent)).one().autonomy == "ask"
        assert s.exec(select(BetaReader)).one().token != "old"
        assert s.exec(select(BetaRound)).one().status == "closed"
        assert s.exec(select(Message)).one().body == "Keep this conversation"
        assert s.exec(select(ChapterVersion)).one().text == "Novel"
    client.delete(base).raise_for_status()
    url = single(client)
    preview = client.get(url).json()
    vault = settings().data_dir / "recycle" / preview["id"]
    (vault / "new.png").write_bytes(b"image")
    assert client.post(url + "/purge", json=preview).status_code == 409
    preview = client.get(url).json()
    client.post(url + "/purge", json=preview).raise_for_status()
    assert client.post("/api/projects/restore", files={"file": ("old.zip", old)}).status_code == 400
    assert not list((settings().data_dir / "recycle").iterdir())
    with Session(engine()) as s:
        assert "Novel" not in str([r.payload for r in s.exec(select(RetentionRecord))])


def test_media_shared_by_entries_and_reuploaded_before_purge(client, project):
    pid = project["id"]
    with Session(engine()) as s:
        media = Media(project_id=pid, sha256="a" * 64, content_type="image/png")
        s.add(media)
        s.flush()
        mid = media.id
        path = retention.file_path(media)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"image")
        for name in ("A", "B"):
            s.add(CodexEntry(project_id=pid, kind="character", name=name, image_media_id=mid))
        s.commit()
    with Session(engine()) as s:
        a, b = s.exec(select(CodexEntry)).all()
        a.image_media_id = None
        s.commit()
        assert client.delete("/api/media/" + mid).status_code == 409
        assert path.exists() and b.image_media_id == mid
        b.image_media_id = None
        s.commit()
    client.delete("/api/media/" + mid).raise_for_status()
    url = single(client)
    old = client.get(url).json()
    with Session(engine()) as s:
        s.add(Media(project_id=pid, sha256="a" * 64, content_type="image/png"))
        s.commit()
    assert client.post(url + "/purge", json=old).status_code == 409
    preview = client.get(url).json()
    assert preview["shared"] == 1
    client.post(url + "/purge", json=preview).raise_for_status()
    assert path.read_bytes() == b"image"
