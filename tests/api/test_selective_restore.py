"""Workspace rehearsals only ever see pytest's data and synthetic destination."""

import hashlib
import io
import sqlite3
import zipfile
from contextlib import closing

import pytest
from cryptography.fernet import Fernet
from sqlmodel import Session

from server.db import engine
from server.models import Connection
from server.services import backup_policy as policy

URL = "/api/setup"


@pytest.fixture
def destination(monkeypatch, tmp_path_factory):
    folder = tmp_path_factory.mktemp("independent")
    (folder / ".novelos-target").touch()
    monkeypatch.setenv("NOVEL_OS_BACKUP_DIR", str(folder))
    monkeypatch.setenv("NOVEL_OS_BACKUP_KEY", Fernet.generate_key().decode())
    return folder


def test_setup_is_read_only(client, project, monkeypatch):
    monkeypatch.delenv("NOVEL_OS_BACKUP_DIR", raising=False)
    with Session(engine()) as session:
        session.add(Connection(provider="openai", api_key="never-send-me"))
        session.commit()
    response = client.get(URL)
    assert response.headers["cache-control"] == "no-store"
    assert "never-send-me" not in response.text
    data = response.json()
    assert data["books"] == 1 and data["providers"] == ["openai"]
    assert data["connected"] and data["revision"] == data["head"]
    assert not data["backup"]["cloud"] and not data["backup"]["ready"]
    assert client.post(URL + "/backup").status_code == 409
    assert not policy._queue().exists()


def test_rehearse_workspace_without_overwriting_newer_work(client, project, destination):
    base = "/api/projects/" + project["id"] + "/chapters"
    client.post(base, json={"text": "An original line"}).raise_for_status()
    client.post(base + "/1/versions", json={}).raise_for_status()
    client.post("/api/projects", json={"title": "Second book"}).raise_for_status()
    with Session(engine()) as session:
        session.add(Connection(provider="openai", api_key="secret-to-exclude"))
        session.commit()
    result = client.post(URL + "/backup")
    assert result.is_success, result.text
    info = result.json()
    assert (info["books"], info["chapters"], info["versions"]) == (2, 1, 1)
    archive = destination / info["archive"]
    encrypted = archive.read_bytes()
    assert b"An original line" not in encrypted
    snapshot = destination / "test-copy.db"
    with zipfile.ZipFile(io.BytesIO(policy._cipher().decrypt(encrypted))) as z:
        snapshot.write_bytes(z.read("novel_os.db"))
    with closing(sqlite3.connect(snapshot)) as copy:
        assert copy.execute("select text from chapter").fetchone() == ("An original line",)
        assert copy.execute("select api_key from connection").fetchone() == ("",)
    client.patch(base + "/1", json={"text": "Newer writing"}).raise_for_status()
    body = {"name": archive.name}
    assert client.post(URL + "/preview", json=body).json()["status"] == "verified"
    archive.write_bytes(encrypted[:-10])
    assert client.post(URL + "/preview", json=body).status_code == 409
    assert client.post(URL + "/preview", json={"name": "../novel_os.db"}).status_code == 409
    assert client.get(base + "/1").json()["text"] == "Newer writing"


def test_missed_backup_queues_and_retries(client, project, destination, monkeypatch):
    marker = destination / ".novelos-target"
    marker.unlink()
    assert client.post(URL + "/backup").json()["status"] == "queued"
    assert client.get(URL).json()["backup"]["queued"]
    assert not list(destination.iterdir())
    marker.touch()
    usage = policy.shutil.disk_usage
    monkeypatch.setattr(policy.shutil, "disk_usage", lambda _: type("Storage", (), {"free": 1}))
    assert client.post(URL + "/backup").json()["status"] == "queued"
    monkeypatch.setattr(policy.shutil, "disk_usage", usage)
    assert client.post(URL + "/backup").json()["status"] == "verified"
    assert not client.get(URL).json()["backup"]["queued"]
    assert len(list(destination.glob("*.nosbackup"))) == 1


def test_interrupted_snapshot_leaves_visible_retry_and_last_verified_copy(client, project, destination, monkeypatch):
    previous = destination / client.post(URL + "/backup").json()["archive"]
    original = previous.read_bytes()

    def interrupted(cipher):
        raise InterruptedError

    with monkeypatch.context() as patch:
        patch.setattr(policy, "_pack", interrupted)
        assert client.post(URL + "/backup").status_code == 409
    assert client.get(URL).json()["backup"]["queued"]
    assert list(destination.glob("*.nosbackup")) == [previous]
    assert previous.read_bytes() == original
    assert client.post(URL + "/preview", json={"name": previous.name}).json()["status"] == "verified"
    assert client.get(URL).json()["backup"]["queued"]
    assert client.post(URL + "/backup").json()["status"] == "verified"
    assert not client.get(URL).json()["backup"]["queued"]


def test_backup_rejects_incomplete_media_and_preserves_last_copy(client, project, destination):
    from server.models import Media
    from server.publish.media import file_path

    with Session(engine()) as session:
        media = Media(project_id=project["id"], sha256=hashlib.sha256(b"art").hexdigest(),
                      content_type="image/png", size=3)
        path = file_path(media)
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(b"art")
        session.add(media)
        session.commit()
    archive = destination / client.post(URL + "/backup").json()["archive"]
    original = archive.read_bytes()
    path.write_bytes(b"bad")
    assert client.post(URL + "/backup").status_code == 409
    assert archive.read_bytes() == original
    assert list(destination.glob("*.nosbackup")) == [archive]
    assert client.post(URL + "/preview", json={"name": archive.name}).json()["files"] == 1


def test_offline_extraction_only_into_new_directory(client, project, destination, tmp_path, monkeypatch):
    import sys

    backup = destination / client.post(URL + "/backup").json()["archive"]
    output = tmp_path / "inspection"
    monkeypatch.setattr(sys, "argv", ["backup_policy", str(backup), "--extract", str(output)])
    policy.main()
    db = output / "novel_os.db"
    with closing(sqlite3.connect(db)) as copy:
        assert copy.execute("SELECT id FROM project").fetchone() == (project["id"],)
    before = db.read_bytes()
    with pytest.raises(SystemExit, match="2"):
        policy.main()
    assert db.read_bytes() == before


def test_reject_destination_inside_working_data(client, project, tmp_path, destination, monkeypatch):
    monkeypatch.setenv("NOVEL_OS_BACKUP_DIR", str(tmp_path / "media"))
    assert client.post(URL + "/backup").status_code == 409
    assert not policy._queue().exists()


def test_empty_workspace_still_requires_a_book_or_a_universe_release(client, destination):
    result = client.post(URL + "/backup")
    assert result.status_code == 409
    assert not list(destination.glob("*.nosbackup"))
