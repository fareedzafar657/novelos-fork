"""Synthetic evidence and independent book histories (E1-E3)."""

import hashlib
import json

import pytest
from test_source_isolation import REF, book, register
from test_universe_membership import OTHER, change

FACT = {"subject": "Arch", "domain": "Places", "attribute": "name", "value": "East Arch", "basis": "explicit", "quality": 95}


def ok(response):
    assert response.is_success, response.text
    return response.json()


def setup(client):
    uid = ok(client.post("/api/universes", json=OTHER))["universe_id"]
    return "/api/universes/" + uid + "/evidence", "/api/sources/library/" + uid


def source(client, root, title, family="guide"):
    return ok(register(client, root, dict(REF, title=title, family=family, destination="candidate")))["id"]


def submit(client, url, receipt, **fields):
    return ok(client.post(url + "/claims", json={**FACT, "receipt": receipt, **fields}))


def confirmed(client, url, **fields):
    return {"confirmation": ok(client.get(url))["confirmation"], "reason": "Edition checked", **fields}


def approve(client, url, *items):
    ok(client.post(url + "/decide", json=confirmed(client, url, ids=[i["id"] for i in items], action="approve")))


def publish(client, url):
    return ok(client.post(url + "/publish", json=confirmed(client, url)))["id"]


def link(client, name, key):
    project = ok(client.post("/api/projects", json={"title": name}))
    change(client, project, key)
    return "/api/projects/" + project["id"] + "/evidence"


def apply(client, url, action, **fields):
    return ok(client.put(url, json=confirmed(client, url, action=action, **fields)))


@pytest.mark.parametrize("order", ["AB", "BA"])
def test_pilot(client, order):
    url, root = setup(client)
    primary = source(client, root, "Original")
    guide = submit(client, url, primary, aliases=["Stone arch"])
    fid = guide["fact"]
    copies = [submit(client, url, source(client, root, str(n), "wiki"), copied_from=guide["id"])
              for n in range(3)]
    manga = submit(client, url, source(client, root, "Vol. 1", "manga"), value="West")
    people = [submit(client, url, primary, subject=n, aliases=["Hill"]) for n in ("A Hill", "B Hill")]
    indirect = submit(client, url, copies[0]["receipt"], subject="Bird", unseen="Unseen guide")
    fanon = submit(client, url, copies[1]["receipt"], subject="Myth", basis="fanon")
    approve(client, url, guide, *copies, manga, *people, indirect, fanon)
    key = publish(client, url)
    books = {n: link(client, n, key) for n in order}
    for n in order:
        path = books[n]
        for spelling in ("Arch", "stone ARCH"):
            matched = ok(client.post(path + "/resolve", json={"name": spelling}))
            assert matched["subjects"] == ["Arch"]
        assert ok(client.post(path + "/resolve", json={"name": "Hill"}))["status"] == "ambiguous"
        facts = ok(client.get(path))["facts"]
        assert facts[fid]["support"] == 2 and facts[fid]["status"] == "disputed"
        assert facts[indirect["fact"]]["status"] == "indirect"
        assert facts[fanon["fact"]]["value"] is None
        if n == "B":
            apply(client, path, "prefer", fact=fid, claim=manga["id"])
    assert ok(client.get(books["A"]))["facts"][fid]["value"] is None
    assert ok(client.get(books["B"]))["facts"][fid]["value"] == "West"
    assert apply(client, books["B"], "reset", fact=fid)["facts"][fid]["status"] == "disputed"
    ranked = apply(client, books["B"], "rule", rule={"family": "guide", "domain": "Places", "rank": 92})
    assert ranked["facts"][fid]["value"] == "East Arch"
    assert ok(client.get(books["A"]))["facts"][fid]["status"] == "disputed"
    assert apply(client, books["B"], "inherit")["facts"][fid]["value"] is None
    client.post(root + "/" + primary + "/remove").raise_for_status()
    view = ok(client.get("/api/universes/releases/" + key + "/evidence"))
    assert view["unavailable"] == 6 and len(view["facts"][fid]["accounts"]) == 1
    assert "East Arch" not in str(view["facts"][fid])


def test_release_correction(client):
    url, root = setup(client)
    rid = source(client, root, "Guide")
    first = submit(client, url, rid)
    second = submit(client, url, rid, attribute="height", value="low")
    approve(client, url, first, second)
    old = publish(client, url)
    a, b, c = [link(client, name, old) for name in "ABC"]
    apply(client, a, "auto")
    apply(client, b, "manual")
    fid = first["fact"]
    apply(client, b, "override", fact=fid, value="North")
    stale = confirmed(client, b, action="adopt")
    for item, value in [(first, "Old East Arch"), (second, "tall")]:
        correction = submit(client, url, rid, attribute=item["attribute"], value=value,
                            replaces=item["id"], basis="retcon")
        approve(client, url, correction)
    new = publish(client, url)
    assert client.put(b, json=stale).status_code == 409
    assert ok(client.get(a))["current"] == new
    assert ok(client.get(c))["current"] == old
    assert client.put(c, json=confirmed(client, c, action="adopt")).status_code == 409
    assert len(apply(client, b, "defer")["changes"]) == 2
    chosen = apply(client, b, "select", fact=fid)
    assert chosen["facts"][fid]["value"] == "Old East Arch"
    assert chosen["facts"][second["fact"]]["value"] == "low"
    undone = apply(client, b, "undo", fact=fid)
    assert undone["facts"][fid]["override"]["value"] == "North"
    assert undone["facts"][fid]["value"] == "East Arch"
    assert apply(client, b, "adopt")["current"] == new
    assert ok(client.get(c))["facts"][fid]["value"] == "East Arch"
    client.post(root + "/" + rid + "/remove").raise_for_status()
    for path in (a, b, c):
        assert ok(client.get(path))["facts"] == {}


def test_automatic_and_scope(client, project):
    url, root = setup(client)
    private = ok(register(client, book(project), REF))
    assert client.post(url + "/claims", json=dict(FACT, receipt=private["id"])).status_code == 404
    rule = {"domain": "Places", "family": "guide", "rank": 90, "automatic": 90}
    data = confirmed(client, url, rule=rule)
    ok(client.put(url + "/policy", json=data))
    assert client.put(url + "/policy", json=data).status_code == 409
    blob = b"East Arch"
    meta = dict(REF, destination="candidate", family="guide", storage="managed", filename="note.txt",
                digest=hashlib.sha256(blob).hexdigest(), rights=["retain", "extract"])
    token = ok(client.post(root + "/preview", json=meta))["confirmation"]
    rid = ok(client.post(root + "/register", data={"metadata": json.dumps(meta), "confirmation": token},
                         files={"file": ("note.txt", blob)}))["id"]
    client.post(root + "/" + rid + "/extract", json={}).raise_for_status()
    auto = submit(client, url, rid, unit="1")
    assert auto["decisions"][0]["method"] == "automatic"
    other = submit(client, url, rid, unit="1", value="South")
    assert not other["decisions"]
    approve(client, url, other)
    ok(client.put(url + "/policy", json=confirmed(client, url, fact=auto["fact"], claim=other["id"])))
    key = publish(client, url)
    view = ok(client.get("/api/universes/releases/" + key + "/evidence"))
    assert view["facts"][auto["fact"]]["value"] == "South"
    assert view["manifest"]["policy"] == 2
    assert view["manifest"]["versions"][auto["id"]]["unit"] == "1"


def test_translation_dependency_and_template_carry(client):
    from test_language_profiles import PAIR, unit

    url, root = setup(client)
    a = unit(client, root, "Dusk", "A")
    b = unit(client, root, "Twilight", "B")
    lang = root + "/language"
    ok(client.post(lang + "/compare", json=dict(PAIR, origin=a, reference=b)))
    entry, = ok(client.get(lang + "/history"))
    item = submit(client, url, **a, translation=entry["id"])
    assert not item["decisions"]
    approve(client, url, item)
    key = publish(client, url)
    path = link(client, "Follower", key)
    apply(client, path, "auto")
    next_key = ok(client.post(url.removesuffix("/evidence") + "/releases",
                              json={"config": dict(OTHER, name="Updated"), "base_release_id": key}))["id"]
    assert not ok(client.get(path))["compatible"]
    assert client.put(path, json=confirmed(client, path, action="adopt")).status_code == 409
    view = "/api/universes/releases/" + next_key + "/evidence"
    assert ok(client.get(view))["manifest"]["predecessor"] == key
    assert ok(client.get(view))["facts"][item["fact"]]["status"] == "indirect"
    client.post(root + "/" + b["receipt"] + "/remove").raise_for_status()
    assert ok(client.get(view))["facts"] == {}
    assert ok(client.get(path))["facts"] == {}


def test_workspace_rehearsal_with_reviewed_evidence(client, tmp_path_factory, monkeypatch):
    import io
    import sqlite3
    import zipfile
    from contextlib import closing

    from cryptography.fernet import Fernet

    folder = tmp_path_factory.mktemp("evidence-backup")
    (folder / ".novelos-target").touch()
    key = Fernet.generate_key()
    monkeypatch.setenv("NOVEL_OS_BACKUP_DIR", str(folder))
    monkeypatch.setenv("NOVEL_OS_BACKUP_KEY", key.decode())
    url, root = setup(client)
    item = submit(client, url, source(client, root, "Original"))
    approve(client, url, item)
    version = publish(client, url)
    project = link(client, "First", version)
    apply(client, project, "override", fact=item["fact"], value="North")
    archive = folder / ok(client.post("/api/setup/backup"))["archive"]
    snapshot = folder / "copy.db"
    with zipfile.ZipFile(io.BytesIO(Fernet(key).decrypt(archive.read_bytes()))) as z:
        snapshot.write_bytes(z.read("novel_os.db"))
    with closing(sqlite3.connect(snapshot.as_uri() + "?mode=ro", uri=True)) as db:
        assert not db.execute("PRAGMA foreign_key_check").fetchall()
        data, = db.execute("SELECT data FROM evidencemanifest WHERE release_id=?", (version,)).fetchone()
        assert json.loads(data)["members"] == {item["id"]: 1}
        assert "East Arch" not in data
        assert "North" in db.execute("SELECT preferences FROM bookreview").fetchone()[0]
