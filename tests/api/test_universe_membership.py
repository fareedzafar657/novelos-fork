"""T11: synthetic books and an editable data-only template, never the user's workspace."""

import io
import json
import sqlite3
import zipfile
from contextlib import closing
from pathlib import Path

import pytest
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session

from server.db import engine
from server.models import UniverseMembership

LIB = "/api/universes"
BOOKS = "/api/projects"
STARTER = json.loads((Path(__file__).parents[2] / "web/components/universes/naruto.json").read_text(encoding="utf8"))
OTHER = {"format_version": 1, "name": "Orchard", "aliases": [{"alias": "Konoha", "target": "A passenger"}]}


def approve(client, url, release):
    body = {"release_id": release}
    preview = client.post(url + "/preview", json=body)
    assert preview.is_success, preview.text
    return {**body, "confirmation": preview.json()["confirmation"]}


def change(client, book, release):
    url = BOOKS + "/" + book["id"] + "/universe"
    response = client.put(url, json=approve(client, url, release))
    assert response.is_success, response.text
    return response.json()


def lookup(client, book):
    return client.post(BOOKS + "/" + book["id"] + "/universe/resolve", json={"alias": "  KONOHA "})


def test_preview_link_reverse_and_reject_crossover(client, project):
    a = client.post(LIB, json=STARTER).json()
    b = client.post(LIB, json=OTHER).json()
    other = client.post(BOOKS, json={"title": "Other"}).json()
    base = BOOKS + "/" + project["id"]
    client.post(base + "/chapters", json={"text": "Legacy book"}).raise_for_status()
    before = client.get(base).json()
    url = base + "/universe"
    approval = approve(client, url, a["id"])
    assert before["universe"] is None and client.get(base).json() == before
    client.patch(base, json={"title": "Revised"}).raise_for_status()
    assert client.put(url, json=approval).status_code == 409
    original = client.get(base).json()
    assert change(client, project, a["id"])["chapters"] == 1
    assert client.get(BOOKS + "/" + other["id"]).json() == other
    assert client.post(url + "/preview", json={"release_id": b["id"]}).status_code == 409
    assert client.put(url, json={**approval, "release_id": b["id"]}).status_code == 409
    with Session(engine()) as s:
        s.add(UniverseMembership(project_id=project["id"], release_id=b["id"]))
        with pytest.raises(IntegrityError):
            s.commit()
    change(client, other, b["id"])
    assert lookup(client, project).json()["target"] == "Konohagakure"
    assert lookup(client, other).json()["target"] == "A passenger"
    change(client, project, None)
    assert lookup(client, project).status_code == 404
    assert client.get(base).json() == original
    assert client.get(base + "/chapters/1").json()["text"] == "Legacy book"
    assert lookup(client, other).json()["release_id"] == b["id"]


def test_immutable_shared_release_and_explicit_rollback(client, project):
    old = client.post(LIB, json=STARTER).json()
    sibling = client.post(BOOKS, json={"title": "Sibling"}).json()
    for book in (sibling, project):
        change(client, book, old["id"])
    path = LIB + "/" + old["universe_id"] + "/releases"
    body = {"base_release_id": old["id"], "config": {**STARTER, "aliases": OTHER["aliases"]}}
    new = client.post(path, json=body).json()
    assert new["number"] == 2 and new["universe_id"] == old["universe_id"]
    assert client.post(path, json=body).status_code == 409
    assert client.get(LIB + "/releases/" + old["id"]).json()["config"] == STARTER
    assert all(b["universe"]["number"] == 1 for b in client.get(BOOKS).json())
    change(client, project, new["id"])
    assert lookup(client, project).json()["target"] == "A passenger"
    assert lookup(client, sibling).json()["target"] == "Konohagakure"
    change(client, project, old["id"])
    assert lookup(client, project).json()["target"] == "Konohagakure"


def test_invalid_config_has_no_side_effects(client):
    for invalid in ({"format_version": 2}, {"name": " "}, {"project_id": "hidden"},
                    {"aliases": OTHER["aliases"] + [{"alias": " KONOHA ", "target": "ambiguous"}]}):
        assert client.post(LIB, json={**OTHER, **invalid}).status_code == 422
    response = client.get(LIB)
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == []


def test_local_restore_keeps_pin_portable_book_does_not(client, project):
    release = client.post(LIB, json=OTHER).json()
    change(client, project, release["id"])
    base = BOOKS + "/" + project["id"]
    data = client.get(base + "/backup").content
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        assert release["id"].encode() not in z.read("book.json")
    portable = client.post(BOOKS + "/restore", files={"file": ("book.zip", data)})
    portable.raise_for_status()
    assert client.get(BOOKS + "/" + portable.json()["id"]).json()["universe"] is None
    client.delete(base).raise_for_status()
    item, = client.get("/api/recovery").json()["items"]
    client.post("/api/recovery/" + item["id"] + "/restore", json={}).raise_for_status()
    assert client.get(base).json()["universe"]["release_id"] == release["id"]


def test_workspace_recovery_preserves_library_and_pin(client, project, tmp_path_factory, monkeypatch):
    from cryptography.fernet import Fernet

    folder = tmp_path_factory.mktemp("universe-backup")
    (folder / ".novelos-target").touch()
    monkeypatch.setenv("NOVEL_OS_BACKUP_DIR", str(folder))
    key = Fernet.generate_key()
    monkeypatch.setenv("NOVEL_OS_BACKUP_KEY", key.decode())
    assert client.post(LIB + "/validate", json=STARTER).json() == STARTER
    assert not client.get(LIB).json()
    release = client.post(LIB, json=STARTER).json()
    change(client, project, release["id"])
    result = client.post("/api/setup/backup")
    assert result.is_success, result.text
    archive = folder / result.json()["archive"]
    snapshot = folder / "copy.db"
    with zipfile.ZipFile(io.BytesIO(Fernet(key).decrypt(archive.read_bytes()))) as z:
        snapshot.write_bytes(z.read("novel_os.db"))
    with closing(sqlite3.connect(snapshot.as_uri() + "?mode=ro", uri=True)) as db:
        rows = db.execute("""
            SELECT u.id, r.id, r.config FROM universemembership m
            JOIN universerelease r ON r.id = m.release_id
            JOIN universe u ON u.id = r.universe_id
            WHERE m.project_id = ?
        """, (project["id"],)).fetchall()
    (uid, rid, config), = rows
    assert (uid, rid, json.loads(config)) == (release["universe_id"], release["id"], STARTER)
