"""Acceptance tests for Unicode editor transactions, scoped learning and selective rollback."""

from sqlmodel import Session
from test_release_policy import ok
from test_writing_modes import book as book
from test_writing_modes import command, request, wait

from server import llm
from server.db import engine
from server.models.suggest_extra import Suggestion
from server.services.voice import get_style_guide
from server.voice import learn


def chapter(client, project, text):
    url = "/api/projects/" + project["id"] + "/chapters"
    ok(client.post(url, json={"text": text}))
    return url + "/1"


def report(client, url):
    return ok(client.get(url + "/writing/origins"))


def classify(client, url, origin, scope="chapter", index=0, weight=0):
    info = report(client, url)
    revisions = info["revisions"]
    if scope != "manuscript":
        revisions = {info["chapter_id"]: revisions[info["chapter_id"]]}
    return ok(client.post(url + "/writing/origins", json={
        "scope": scope, "index": index, "origin": origin, "eligible": bool(weight),
        "weight": weight, "revisions": revisions}))


def test_transactions_snapshot_and_weights(client, project):
    url = chapter(client, project, "雪 blue")
    base = url.rsplit("/chapters", 1)[0]
    text = "雪\n\nblue sky"
    edits = [{"start": 1, "end": 2, "insert": "\n\n"},
             {"start": 7, "end": 7, "insert": " sky", "kind": "paste"}]
    ok(client.patch(url, json={"text": text, "edits": edits}))
    info = report(client, url)
    assert info["words"]["unknown"] == 1 and info["weighted"] == 2
    assert info["paragraph"][1]["start"] == 3
    ok(client.patch(url, json={"text": "雪\n\nblue", "edits": [
        {"start": 7, "end": 11, "insert": "", "kind": "history"}]}))
    assert report(client, url)["words"]["unknown"] == 0
    ok(client.patch(url, json={"text": text, "edits": [
        {"start": 7, "end": 7, "insert": " sky", "kind": "history"}]}))
    assert report(client, url)["words"]["unknown"] == 1
    classify(client, url, "mixed", "paragraph", 1, .5)
    snapshot = ok(client.post(url + "/versions", json={"note": "mixed"}))
    expected = report(client, url)
    assert expected["weighted"] == 2 and expected["words"]["mixed"] == 2
    classify(client, url, "external")
    assert not report(client, url)["weighted"]
    ok(client.post(base + "/versions/" + snapshot["id"] + "/restore"))
    assert report(client, url)["spans"] == expected["spans"]
    assert client.patch(url, json={"text": "wrong", "edits": edits}).status_code == 409


def test_partial_accept_and_undo_keeps_later_work(client, book):
    path, ch, _ = book
    key = request(client, path, command(ch, protected={"start": 0, "end": 8}))
    wait(client, path, key)
    body = {**key, "excerpt": {"start": 0, "end": 5}, "original": {"start": 0, "end": 4}}
    assert client.post(path + "/accept", json=body).status_code == 422
    body["original"] = {"start": 9, "end": 13}
    accepted = ok(client.post(path + "/accept", json=body))
    assert accepted["text"] == "Keep me. Glass me."
    info = report(client, path[:-8])
    assert info["words"]["ai-assisted"] == 1 and info["weighted"] == 3.25
    receipt = info["spans"][1]["source"]
    c = ok(client.patch(path[:-8], json={"text": "New. " + accepted["text"] + " Later."}))
    undo = {"revision": c["revision"], "chapter_id": c["id"], "receipt": receipt}
    restored = ok(client.post(path + "/undo", json=undo))
    assert restored["text"] == "New. Keep me. Edit me. Later."
    assert report(client, path[:-8])["weighted"] == 6
    assert client.post(path + "/undo", json=undo).status_code == 409


def test_import_voice_dependencies_and_scope(client, monkeypatch):
    body = b"# Book\n\n## Chapter 1\n\nFirst lesson.\n\n* * *\n\nForeign words.\n\n## Chapter 2\n\nOther work."
    pid = ok(client.post("/api/projects/import", files={"file": ("work.md", body)}))["project"]["id"]
    root = "/api/projects/" + pid
    url = root + "/chapters/1"
    assert report(client, url)["weighted"] == 0
    ok(client.post(root + "/voice/samples", json={"chapter": 1}))
    assert client.post(root + "/voice/learn").status_code == 400
    classify(client, url, "human", "manuscript", weight=1)
    classify(client, url, "external", "scene", 1)
    prompts = []

    def fake(s, system, user, **kwargs):
        prompts.append(user)
        return '{"style_guide":"Use verbs."}', None, "fake"

    monkeypatch.setattr(llm, "complete", fake)
    learn.learn(pid)
    assert "First lesson" in prompts[-1] and "Foreign words" not in prompts[-1]
    classify(client, root + "/chapters/2", "unknown")
    assert not ok(client.get(root + "/voice/profile"))["stale"]
    classify(client, url, "ai-assisted", "paragraph", 0, .75)
    assert ok(client.get(root + "/voice/profile"))["stale"]
    with Session(engine()) as s:
        assert not get_style_guide(s, pid)
    learn.learn(pid)
    assert not ok(client.get(root + "/voice/profile"))["stale"]
    info = report(client, url)
    invalid = {"origin": "external", "scope": "manuscript", "eligible": True, "weight": 1,
               "revisions": info["revisions"]}
    assert client.post(url + "/writing/origins", json=invalid).status_code == 422
    ok(client.patch(root + "/chapters/2", json={"text": "Later"}))
    assert client.post(url + "/writing/origins", json={**invalid, "origin": "human"}).status_code == 409


def test_suggestion_credit_only_after_accept(client, project, monkeypatch):
    monkeypatch.setenv("NOVEL_OS_NO_EMBED", "1")
    url = chapter(client, project, "Red gate.")
    with Session(engine()) as s:
        items = [Suggestion(project_id=project["id"], chapter=1, quote="Red", replacement=x)
                 for x in ("Green", "Blue")]
        keys = [x.id for x in items]
        s.add_all(items)
        s.commit()
    before = report(client, url)
    ok(client.post(url + "/suggestions/" + keys[0] + "/dismiss"))
    assert report(client, url)["spans"] == before["spans"]
    ok(client.post(url + "/suggestions/" + keys[1] + "/accept"))
    info = report(client, url)
    assert info["words"]["ai-assisted"] == 1 and info["weighted"] == 1.25
    saved = ok(client.get(url))
    restored = ok(client.post(url + "/writing/undo", json={
        "chapter_id": saved["id"], "revision": saved["revision"], "receipt": info["spans"][0]["source"]}))
    assert restored["text"] == "Red gate." and report(client, url)["spans"] == before["spans"]


def test_repeated_ranges_bulk_undo_and_scene_recovery(client, project):
    from test_find_replace import _find, _picks, _replace
    from test_retention import single

    pid = project["id"]
    url = chapter(client, project, "orchard\n\n* * *\n\norchard")
    classify(client, url, "external", "scene", 1)
    before = report(client, url)
    changes = ok(_replace(client, pid, _picks(_find(client, pid), lambda _, m: m["start"] == 0)))["changes"]
    assert report(client, url)["words"]["external"] == 1
    ok(client.post(f"/api/projects/{pid}/replace/undo", json={"changes": [
        {"version_id": c["version_id"], "digest": c["digest"]} for c in changes]}))
    assert report(client, url)["spans"] == before["spans"]
    client.delete(url).raise_for_status()
    ok(client.post(single(client) + "/restore", json={"scene": 1}))
    assert report(client, url)["words"]["external"] == 1
