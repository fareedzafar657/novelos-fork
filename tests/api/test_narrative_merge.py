"""M1.13. Parent and branch revisions, approval, origin preservation and selective undo."""

import pytest
from sqlmodel import Session, select

from server.db import engine
from server.models import Chapter
from server.services import span_origins

BASE = "Rin waited.\n\nNo jump.\n\nThe river slept."


def ok(response):
    assert response.is_success, response.text
    return response.json()


def patch(client, root, text, **updates):
    url = root + "/chapters/1"
    ch = ok(client.get(url))
    return ok(
        client.patch(
            url, json={"expected_revision": ch["revision"], "chapter_id": ch["id"], "text": text, **updates}
        )
    )


def fork(client, root, title, ch):
    proposal = {
        "title": title,
        "point": {"chapter": ch["id"]},
        "variant": "main",
        "revision": 1,
        "perspective_revision": 0,
        "release_id": None,
    }
    token = ok(client.post(root + "/branches/preview", json=proposal))["confirmation"]
    return ok(client.post(root + "/branches", json={"proposal": proposal, "confirmation": token}))["id"]


def review(client, root, selection):
    result = ok(client.post(root + "/merges/preview", json=selection))
    return result, {"selection": selection, "confirmation": result["confirmation"]}


def event(key, kind, hour, **kw):
    return dict(
        id=key, label=key, kind=kind, evidence="roster", actor="Rin", earliest=f"0012-10-09T{hour}:00", **kw
    )


@pytest.fixture
def story(client, project):
    root = "/api/projects/" + project["id"]
    ch = ok(client.post(root + "/chapters", json={"text": BASE}))
    world = {"skills": [{"id": "step", "label": "Step", "evidence": "rules", "training": 60}]}
    ok(client.post(root + "/timeline", json={"world": world}))
    a = fork(client, root, "Lesson", ch)
    b = fork(client, root, "Leap", ch)
    lesson = event("train", "training", 10)
    ok(
        client.post(
            "/api/projects/" + a + "/timeline", json={"revision": 1, "world": {**world, "events": [lesson]}}
        )
    )
    source = "/api/projects/" + b
    changed = patch(client, source, "Rin waited.\n\nShe jumped.\n\nExtra ending.")
    scene = event("jump", "use", 12, chapter=changed["id"], revision=changed["revision"])
    use = {
        "id": "leap",
        "label": "Leap",
        "event": "jump",
        "evidence": "trial",
        "skill": "step",
        "training": "train",
        "completed": 60,
    }
    ok(
        client.post(
            source + "/timeline", json={"revision": 1, "world": {**world, "events": [scene], "uses": [use]}}
        )
    )
    choices = {
        "sources": [a, b],
        "selected": [b + ":events/jump", b + ":uses/leap", b + ":prose/" + ch["id"] + "/1-2"],
    }
    return root, ch, a, b, choices


def test_cross_branch_approval_and_later_edit(client, story):
    root, ch, a, b, choices = story
    path = root + "/merges"
    missing, blocked = review(client, root, choices)
    assert any("events/train" in issue for issue in missing["issues"])
    assert client.post(path, json=blocked).status_code == 409
    assert ok(client.get(root + "/chapters/1"))["text"] == BASE
    choices["selected"].append(a + ":events/train")
    ready, expired = review(client, root, choices)
    assert not ready["issues"]
    current = patch(client, root, BASE.replace("waited", "watched"))
    assert client.post(path, json=expired).status_code == 409
    ready, body = review(client, root, choices)
    assert not ready["issues"]
    group = ok(client.post(path, json=body))["id"]
    assert ok(client.post(path, json=body))["id"] == group
    assert len(ok(client.get(path))) == 1
    merged = ok(client.get(root + "/chapters/1"))
    assert merged["text"] == "Rin watched.\n\nShe jumped.\n\nThe river slept."
    assert merged["revision"] == current["revision"] + 1
    with Session(engine()) as s:
        parent = s.get(Chapter, ch["id"])
        source = s.exec(select(Chapter).where(Chapter.project_id == b)).one()

        def spans(c):
            start = c.text.index("She jumped.")
            return span_origins.cut(c.origins["spans"], start, start + 11)

        assert spans(parent) == spans(source)
    after = ok(client.get(root + "/timeline"))
    assert after["report"]["uses"][0]["status"] == "possible"
    url = path + "/" + group
    stale = ok(client.post(url + "/preview"))
    patch(client, root, merged["text"].replace("slept", "roared"))
    assert client.post(url + "/undo", json={"confirmation": stale["confirmation"]}).status_code == 409
    after["world"]["events"].append(event("callback", "event", 15, requires=["train"]))
    ok(client.post(root + "/timeline", json={"world": after["world"], "revision": after["revision"]}))
    undo = ok(client.post(url + "/preview"))
    assert any("callback" in msg for msg in undo["warnings"])
    ok(client.post(url + "/undo", json={"confirmation": undo["confirmation"]}))
    assert ok(client.get(root + "/chapters/1"))["text"] == "Rin watched.\n\nNo jump.\n\nThe river roared."
    assert [e["id"] for e in ok(client.get(root + "/timeline"))["world"]["events"]] == ["callback"]
    assert client.post(path, json=body).status_code == 409


def test_equipment_block_does_not_discredit_valid_training(client, story):
    root, _ch, a, b, choices = story
    choices["selected"].append(a + ":events/train")
    world = ok(client.get(root + "/timeline"))["world"]
    world["skills"][0].update(inheritance="Gift", equipment="Bell")
    ok(client.post(root + "/timeline", json={"world": world, "revision": 1}))
    source = "/api/projects/" + b + "/timeline"
    view = ok(client.get(source))
    use = view["world"]["uses"][0]
    use.update(inheritance=True, equipment=False)
    ok(client.post(source, json={"world": view["world"], "revision": view["revision"]}))
    blocked, body = review(client, root, choices)
    assert any("uses/leap is impossible" in msg for msg in blocked["issues"])
    assert not any("needs valid training" in msg for msg in blocked["issues"])
    assert any("equipment" in msg for msg in blocked["warnings"])
    assert client.post(root + "/merges", json=body).status_code == 409
    assert ok(client.get(root + "/timeline"))["world"]["events"] == []
    use["equipment"] = True
    ok(client.post(source, json={"world": view["world"], "revision": view["revision"] + 1}))
    assert not review(client, root, choices)[0]["issues"]


def test_conflict_adaptation_and_overlap(client, story):
    root, _ch, a, _b, choices = story
    patch(client, root, BASE.replace("No jump.", "No way."))
    choices["selected"].append(a + ":events/train")
    conflict, _ = review(client, root, choices)
    assert any("overlap" in i for i in conflict["issues"])
    choices["adaptations"] = {choices["selected"][2]: "She considered jumping."}
    ready, body = review(client, root, choices)
    assert not ready["issues"]
    key = ok(client.post(root + "/merges", json=body))["id"]
    patch(client, root, BASE.replace("No jump.", "She changed her mind."))
    assert client.post(root + "/merges/" + key + "/preview").status_code == 409
    assert not ok(client.get(root + "/merges"))[0]["undone"]


def test_scope_and_destination_mechanics(client, story):
    root, _ch, a, _b, choices = story
    assert client.post("/api/projects/" + a + "/merges/preview", json=choices).status_code == 404
    world = ok(client.get(root + "/timeline"))["world"]
    world["skills"][0]["training"] = 120
    ok(client.post(root + "/timeline", json={"world": world, "revision": 1}))
    choices["selected"].append(a + ":events/train")
    preview, _ = review(client, root, choices)
    assert any("uses/leap" in i for i in preview["issues"])
    choices["selected"] = [choices["selected"][2]]
    assert any("events/jump" in i for i in review(client, root, choices)[0]["issues"])
    assert not ok(client.get(root + "/merges"))


def test_source_revision_expires_and_full_undo(client, story):
    root, ch, a, _b, choices = story
    choices["selected"] = [a + ":events/train"]
    _, expired = review(client, root, choices)
    patch(client, "/api/projects/" + a, "A new revision")
    path = root + "/merges"
    assert client.post(path, json=expired).status_code == 409
    _, body = review(client, root, choices)
    key = ok(client.post(path, json=body))["id"]
    url = path + "/" + key
    token = ok(client.post(url + "/preview"))["confirmation"]
    ok(client.post(url + "/undo", json={"confirmation": token}))
    assert ok(client.get(root + "/timeline"))["world"]["events"] == []
    assert ok(client.get(root + "/chapters/1"))["revision"] == ch["revision"]


def test_relationship_conflict_and_pin_drift(client, story):
    root, _ch, a, _b, _choices = story
    branch = "/api/projects/" + a
    for url, key, score in [(root, "guarded", -2), (branch, "trust", 4)]:
        if url == root:
            ok(
                client.post(
                    root + "/timeline",
                    json={"revision": 1, "world": ok(client.get(branch + "/timeline"))["world"]},
                )
            )
        entry = {
            "kind": "relationship",
            "id": key,
            "event": "train",
            "observer": "Nao",
            "audience": "Mori",
            "text": "Hesitation",
            "dimension": "trust",
            "layer": "perceived",
            "score": score,
            "evidence": "testimony",
        }
        ok(client.post(url + "/perspectives", json={"revision": 0, "timeline_revision": 2, "entry": entry}))
    choices = {"sources": [a], "selected": [a + ":perspectives/trust"]}
    preview, body = review(client, root, choices)
    assert any("relationship" in msg for msg in preview["issues"])
    assert client.post(root + "/merges", json=body).status_code == 409
    pin = {
        "release_id": ok(client.post("/api/universes", json={"format_version": 1, "name": "New edition"}))["id"]
    }
    token = ok(client.post(branch + "/universe/preview", json=pin))
    ok(client.put(branch + "/universe", json={**pin, "confirmation": token["confirmation"]}))
    assert client.post(root + "/merges/preview", json=choices).status_code == 409


def test_scene_anchors_and_atomic_restore(client, project):
    root = "/api/projects/" + project["id"]
    ok(client.post(root + "/chapters", json={"text": ""}))

    def doc(second):
        return {
            "type": "doc",
            "content": [
                {"type": "paragraph", "attrs": {"blockId": key}, "content": [{"type": "text", "text": text}]}
                for key, text in [("a", "Yes."), ("b", second)]
            ],
        }

    ch = patch(client, root, "Yes.\n\nYes.", doc=doc("Yes."))
    ok(client.post(root + "/timeline", json={"world": {}}))
    branch = fork(client, root, "Echo", ch)
    source = "/api/projects/" + branch
    changed = patch(client, source, "Yes.\n\nNo.", doc=doc("No."))
    linked = event("reply", "event", 10, chapter=changed["id"], scene="b", revision=changed["revision"])
    ok(client.post(source + "/timeline", json={"world": {"events": [linked]}, "revision": 1}))
    selected = {
        "sources": [branch],
        "selected": [branch + ":prose/" + ch["id"] + "/1-2", branch + ":events/reply"],
    }
    preview, body = review(client, root, selected)
    assert not preview["issues"]
    group = ok(client.post(root + "/merges", json=body))["id"]
    final = ok(client.get(root + "/chapters/1"))
    assert final["doc"] == doc("No.")
    assert ok(client.get(root + "/timeline"))["world"]["events"][0]["revision"] == final["revision"]
    url = root + "/merges/" + group
    token = ok(client.post(url + "/preview"))["confirmation"]
    ok(client.post(url + "/undo", json={"confirmation": token}))
    assert ok(client.get(root + "/chapters/1"))["doc"] == doc("Yes.")
    assert not ok(client.get(root + "/timeline"))["world"]["events"]


def test_failure_rolls_back_entire_group(client, story, monkeypatch):
    from server.services import revisions

    root, ch, a, _b, choices = story
    choices["selected"].append(a + ":events/train")
    _, body = review(client, root, choices)
    monkeypatch.setattr(revisions, "claim", lambda *args, **kw: False)
    assert client.post(root + "/merges", json=body).status_code == 409
    assert not ok(client.get(root + "/merges"))
    assert not ok(client.get(root + "/timeline"))["world"]["events"]
    assert ok(client.get(root + "/chapters/1"))["revision"] == ch["revision"]
