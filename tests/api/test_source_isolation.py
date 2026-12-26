import hashlib
import json

import pytest
from cryptography.fernet import Fernet
from sqlmodel import Session, select

from server.db import engine
from server.models import SourceAsset, SourceReceipt

REF = {"title": "Field notes", "edition": "First", "revision": "1", "locator": "p. 9", "destination": "research",
           "storage": "reference", "family": "wiki"}
CONTENT = b"\x00secret source\xff"
MANAGED = dict(REF, storage="managed", filename="source.pdf", digest=hashlib.sha256(CONTENT).hexdigest(),
               rights=["retain"])


def book(project):
    return "/api/sources/book/" + project["id"]


def review(client, root, data):
    response = client.post(root + "/preview", json=data)
    assert response.is_success, response.text
    return response.json()


def register(client, root, data, content=None, preview=None):
    fields = {"metadata": json.dumps(data), "confirmation": (preview or review(client, root, data))["confirmation"]}
    return client.post(root + "/register", data=fields, files={"file": ("source.pdf", content)} if content else {})


def assets():
    with Session(engine()) as s:
        return list(s.exec(select(SourceAsset.content)))


def test_cancel_and_wrong_destination(client, project):
    url = book(project)
    before = client.get("/api/projects").json()
    token = review(client, url, MANAGED)
    assert client.get(url).json() == [] and not assets()
    assert register(client, url, MANAGED, b"changed", token).status_code == 409
    assert register(client, url, dict(MANAGED, destination="reading"), CONTENT, token).status_code == 409
    assert register(client, url, REF, CONTENT).status_code == 422
    for suffix in ("", "/preview", "/start"):
        assert client.post("/api/projects/import" + suffix, files={"file": ("sample.txt", b"text")},
                           data={"destination": "reading"}).status_code == 422
    assert client.get("/api/projects").json() == before
    assert client.get(url).json() == [] and not assets()


@pytest.mark.parametrize("change", [
    {"url": "file:///private"}, {"url": "https://name:secret@example.org"},
    {"destination": "candidate"}, {"destination": "voice"}, {"rights": ["retain"]},
    {"family": "fanfiction"}, {"destination": "reading", "storage": "external", "path": "a", "rights": ["embed"]},
    {"content": "unauthorized"}, {"locator": " "},
])
def test_fail_closed(client, project, change):
    assert client.post(book(project) + "/preview", json={**REF, **change}).status_code == 422


def test_manual_and_url_receipts(client, project):
    library = client.post("/api/universes", json={"name": "Example", "format_version": 1}).json()
    url = "/api/sources/library/" + library["universe_id"]
    data = dict(REF, destination="candidate", url="https://example.invalid/wiki?oldid=21")
    first = register(client, url, data).json()
    assert first["url"] == data["url"] and first["rights"] == []
    assert review(client, url, data)["duplicates"] == [first["id"]]
    register(client, url, dict(data, previous=first["id"], revision="2", url="")).raise_for_status()
    assert len(client.get(url).json()) == 2
    assert client.get(url).headers["cache-control"] == "no-store"
    assert not client.get(book(project)).json() and not assets()
    assert client.post(url + "/preview", json=dict(data, family="fanfiction")).status_code == 422


def test_independent_grants_and_recycling(client, project):
    a = book(project)
    b = book(client.post("/api/projects", json={"title": "Other"}).json())
    first = register(client, a, MANAGED, CONTENT).json()
    assert "digest" not in first and "asset" not in first
    assert not review(client, b, MANAGED)["duplicates"]
    assert client.post(b + "/" + first["id"] + "/remove").status_code == 404
    second = register(client, b, dict(MANAGED, destination="voice", family="original", creator="Me",
                                     rights=["retain", "style"]), CONTENT).json()
    assert assets() == [CONTENT]
    base = "/api/projects/" + project["id"]
    client.delete(base).raise_for_status()
    assert client.get(a).status_code == 404
    client.post(b + "/" + second["id"] + "/remove").raise_for_status()
    assert assets() == [CONTENT]
    recovery = "/api/recovery/"
    item = recovery + client.get("/api/recovery").json()["items"][0]["id"]
    client.post(item + "/restore", json={}).raise_for_status()
    assert client.get(a).json()[0]["id"] == first["id"]
    client.delete(base).raise_for_status()
    item = recovery + client.get("/api/recovery").json()["items"][0]["id"]
    preview = client.get(item).json()
    assert preview["dependencies"]["source receipts"] == 1
    client.post(item + "/purge", json=preview).raise_for_status()
    assert not assets()
    with Session(engine()) as s:
        assert not s.exec(select(SourceReceipt)).all()


def test_external_relink(client, project, tmp_path_factory, monkeypatch):
    tmp_path = tmp_path_factory.mktemp("outside-studio")
    monkeypatch.setenv("NOVEL_OS_SOURCE_ROOT", str(tmp_path))
    file = tmp_path / "one.txt"
    file.write_bytes(CONTENT)
    data = dict(REF, storage="external", path=file.name, rights=["inspect"])
    url = book(project)
    for unsafe in ("../one.txt", "C:/file", "/etc/passwd", "file:stream"):
        assert client.post(url + "/preview", json=dict(data, path=unsafe)).status_code == 422
    item = url + "/" + register(client, url, data).json()["id"]
    moved = file.rename(tmp_path / "new.txt")
    assert client.post(item + "/check", json={}).json()["status"] == "missing"
    file.write_bytes(b"different")
    assert client.post(item + "/check", json={}).json()["status"] == "changed"
    assert client.post(item + "/check", json={"path": moved.name}).json()["status"] == "relinked"
    assert client.get(url).json()[0]["path"] == moved.name
    client.post(item + "/remove").raise_for_status()
    assert moved.read_bytes() == CONTENT and not assets()


def test_encrypted_workspace_copy(client, project, tmp_path_factory, monkeypatch):
    folder = tmp_path_factory.mktemp("source-backup")
    (folder / ".novelos-target").touch()
    monkeypatch.setenv("NOVEL_OS_BACKUP_DIR", str(folder))
    monkeypatch.setenv("NOVEL_OS_BACKUP_KEY", Fernet.generate_key().decode())
    register(client, book(project), MANAGED, CONTENT).raise_for_status()
    client.post("/api/setup/backup").raise_for_status()
