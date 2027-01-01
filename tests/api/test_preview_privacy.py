"""Synthetic protected preview and evidence refresh boundaries."""
from typing import get_args

from test_audience_scope import Book
from test_finding_scope import ask
from test_release_policy import apply, approve, link, ok, publish, setup, source, submit

from server.routers.access import Preview


def test_every_preview_task_and_revalidation(client, project):
    book = Book(client, project)
    other = Book(client, ok(client.post("/api/projects", json={"title": "Sibling"})))
    other.memory("HIDDEN sibling", pinned=True)
    other.protect()
    chapter = ok(client.post(book.path + "/chapters", json={"text": "HIDDEN manuscript"}))
    thread = ok(client.get(book.path + "/chapters/1/thread"))["id"]
    ok(client.post(book.path + f"/threads/{thread}/messages", json={"body": "HIDDEN conversation"}))
    book.protect()
    book.scene(chapter["id"], 2, 4)
    shared = book.who + ["author"]
    visible = book.memory("Shared lantern", pinned=True)
    book.review(visible, audiences=shared)
    book.review(book.memory("Planning lantern"), audiences=["author", "agent:" + book.aid])
    book.review(book.memory("Scene lantern"))
    book.review(book.memory("HIDDEN future", pinned=True), audiences=shared, known_from=3)
    book.review(book.memory("HIDDEN spoiler"), audiences=shared, reveal_at=5)
    book.review(book.memory("HIDDEN other agent"), audiences=["author", "reader", "narrator", "character:Mori"])
    book.review(book.memory("HIDDEN other POV"), audiences=["reader", "narrator", "character:Ren", "agent:" + book.aid])
    tasks = get_args(Preview.model_fields["task"].annotation)
    assert set(tasks) == {"plan", "draft", "chat", "voice", "revise", "check", "edit"}
    bodies = []
    for task in tasks:
        data = dict(task=task, chapter=1, thread_id=thread, revision=book.rev, agent_id=book.aid)
        bodies.append(data)
        response = client.post(book.url + "/preview", json=data)
        pack = ok(response)
        assert response.headers["cache-control"] == "no-store"
        assert "Shared lantern" in pack["system"] and "HIDDEN" not in response.text
        assert ("Planning lantern" in pack["user"]) == (task == "plan")
        assert ("Scene lantern" in pack["user"]) == (task != "plan")
        status = client.post(book.url + "/preview/status", json=data)
        assert status.headers["cache-control"] == "no-store"
        assert ok(status) == {"snapshot": pack["snapshot"]}
        foreign = dict(data, revision=other.rev)
        for suffix in ("/preview", "/preview/status"):
            denied = client.post(other.url + suffix, json=foreign)
            assert denied.status_code == 403 and "HIDDEN" not in denied.text
    history = ok(client.get(book.url))["history"]
    assert sum(r["operation"].startswith("preview.") for r in history) == len(tasks)
    assert "HIDDEN" not in str(history)
    ok(client.patch(book.path + "/memory/" + visible, json={"content": "HIDDEN changed"}))
    assert ok(client.post(book.url + "/preview/status", json=bodies[-1]))["snapshot"] != pack["snapshot"]
    book.review(visible, revoke=True)
    for data in bodies:
        for suffix in ("/preview", "/preview/status"):
            response = client.post(book.url + suffix, json=data)
            assert response.status_code == 409 and "HIDDEN" not in response.text
        current = ok(book.preview(task=data["task"], chapter=1))
        assert "Shared lantern" not in str(current) and "HIDDEN" not in str(current)


def test_snapshot_tracks_only_effective_evidence(client):
    url, root = setup(client)
    receipt = source(client, root, "Archive")
    item = submit(client, url, receipt)
    approve(client, url, item)
    version = publish(client, url)
    a, b = [link(client, name, version) for name in "AB"]
    apply(client, a, "auto")

    def status(path):
        response = client.post(path + "/context/status", json={"query": "Arch"})
        assert response.headers["cache-control"] == "no-store"
        assert set(ok(response)) == {"snapshot"}
        return ok(response)["snapshot"]

    prior = ask(client, a, "Arch")["snapshot"]
    pinned = status(b)
    assert prior == status(a) and prior != pinned
    change = submit(client, url, receipt, value="New arch", replaces=item["id"], basis="retcon")
    approve(client, url, change)
    assert status(a) == prior
    publish(client, url)
    assert status(a) != prior and status(b) == pinned
    ok(client.post(root + "/" + receipt + "/remove"))
    assert status(b) != pinned


def test_protected_image_prompts_do_not_read_unreviewed_book_fields(client, project):
    book = Book(client, project)
    path = book.path + "/images/prompt"
    assert client.post(path, json={}).headers["cache-control"] == "no-store"
    book.protect()
    for kind in ("cover", "portrait", "map", "image", "reference"):
        assert client.post(path, json={"kind": kind}).status_code == 403
