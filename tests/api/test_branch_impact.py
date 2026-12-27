"""D1. Independent alternatives and explicit approvals against an isolated database."""

from copy import deepcopy

import pytest
from sqlmodel import Session, select

from server.db import engine
from server.models import Memory, ProjectAccess, ReadingShelf, SourceReceipt, WorldTimeline


def ok(response):
    assert response.is_success, response.text
    return response.json() if response.content else None


def record(key, **kw):
    return dict(id=key, label=key, evidence="schedule", **kw)


@pytest.fixture
def branch(client, project):
    root = "/api/projects/" + project["id"]
    ch = ok(client.post(root + "/chapters", json={"text": "Depart."}))

    def event(key, when, kind):
        return record(
            key, kind=kind, actor="Rin", earliest="0012-10-" + when, chapter=ch["id"], revision=ch["revision"]
        )

    world = {
        "events": [
            event("leave", "07T08:00", "departure"),
            event("lesson", "09T12:00", "lesson"),
            event("cutoff", "10T12:00", "deadline"),
            event("learn", "09T13:00", "training"),
            event("practice", "08T11:00", "training"),
            {**event("ready", "10T13:00", "event"), "alternatives": ["learn", "practice"]},
            {**event("both", "10T13:00", "event"), "alternatives": ["learn", "practice"], "needed": 2},
            {**event("unclear", "10T13:00", "event"), "alternatives": ["learn", "unknown"]},
            event("jump", "11T12:00", "use"),
            {**event("callback", "12T15:00", "event"), "requires": ["jump"]},
            {**event("tell", "11T13:00", "testimony"), "actor": "Nao", "about": "leave"},
        ],
        "places": [record("post"), record("gate")],
        "routes": [record("road", origin="post", destination="gate", minimum=4680, maximum=6120)],
        "journeys": [
            record(
                "team", departure="leave", route="road", registration="cutoff", lesson="lesson", attendance="learn"
            )
        ],
        "skills": [record("step", training=60)],
        "uses": [record("move", event="jump", skill="step", training="learn", completed=60)],
    }
    ok(client.post(root + "/timeline", json={"world": world}))
    alternate = deepcopy(world)
    alternate["routes"][0].update(minimum=3600, maximum=4320)
    alternate["uses"][0]["training"] = "practice"
    ok(client.post(root + "/timeline", json={"world": alternate, "variant": "detour"}))
    proposal = {
        "title": "Another road",
        "revision": 1,
        "perspective_revision": 0,
        "point": {"event": "leave"},
        "release_id": None,
        "alternative": "detour",
        "selected": ["routes/road"],
    }
    return root, ch, proposal


def test_detour_and_independent_training(client, branch):
    root, ch, p = branch
    path = root + "/branches"
    original = ok(client.get(root + "/timeline"))

    def review(**kw):
        result = ok(client.post(path + "/preview", json={**p, **kw}))
        return {r["key"]: r for r in result["effects"]}

    rows = review()
    trip = rows["journeys/team"]
    assert trip["before"]["checks"]["registration"]["status"] == "impossible"
    assert trip["after"]["arrival"] == ["0012-10-09T20:00", "0012-10-10T08:00"]
    assert trip["after"]["checks"]["registration"]["guaranteed"]
    assert trip["after"]["checks"]["lesson"]["status"] == "impossible"
    assert rows["events/learn"]["depth"] == 2 and rows["uses/move"]["depth"] == 3
    assert rows["uses/move"]["after"]["status"] == "impossible"
    assert rows["events/callback"]["depth"] == 4
    assert rows["events/callback"]["after"]["review"] == ["uses/move"]
    assert rows["events/practice"]["depth"] is None
    assert rows["events/ready"]["after"]["status"] == "possible"
    assert "practice" in rows["events/ready"]["after"]["checks"][0]["reason"]
    assert rows["events/both"]["after"]["status"] == "impossible"
    assert rows["events/unclear"]["after"]["status"] == "uncertain"
    revised = review(selected=None)
    assert revised["uses/move"]["after"]["status"] == "possible"
    assert "review" not in revised["events/callback"]["after"]
    assert revised["events/learn"]["after"]["status"] == "impossible"
    assert ok(client.get(root + "/timeline")) == original
    assert not ok(client.get(path))["children"]
    assert (
        client.post(path + "/preview", json={**p, "point": {"chapter": ch["id"], "scene": "missing"}}).status_code
        == 422
    )


def test_witness_and_recycle(client, branch):
    root, ch, p = branch
    for i, (key, observer) in enumerate([("witness", "Nao"), ("report", "Mori"), ("independent", "Mori")]):
        entry = {
            "id": key,
            "observer": observer,
            "text": "Rin left",
            "evidence": "note",
            "kind": "observation",
            "event": "leave",
        }
        if i == 1:
            entry.update(kind="testimony", source="witness", event="tell")
        ok(client.post(root + "/perspectives", json={"entry": entry, "timeline_revision": 1, "revision": i}))
    p.update(withdraw=["witness"], perspective_revision=3)
    path = root + "/branches"
    preview = ok(client.post(path + "/preview", json=p))
    assert {r["key"] for r in preview["effects"] if r["removed"]} == {
        "perspectives/witness",
        "perspectives/report",
    }
    body = {"proposal": p, "confirmation": preview["confirmation"]}
    child = ok(client.post(path, json=body))["id"]
    assert client.post(path, json=body).status_code == 409
    target = "/api/projects/" + child
    assert ok(client.get(target + "/perspectives?event=tell"))["active"] == ["independent"]
    assert ok(client.get(target + "/timeline"))["world"]["events"][0]["chapter"] != ch["id"]
    edge = {
        "id": "trust",
        "observer": "Mori",
        "audience": "Nao",
        "text": "Doubts the claim",
        "evidence": "Conflicting stories",
        "kind": "relationship",
        "dimension": "trust",
        "layer": "perceived",
        "score": -2,
        "event": "tell",
    }
    ok(client.post(target + "/perspectives", json={"revision": 1, "timeline_revision": 1, "entry": edge}))
    saved = ok(client.get(target + "/branches/comparison"))["effects"]
    relationship = next(r for r in saved if r["key"] == "perspectives/trust")
    assert (
        relationship["depth"] == 0 and relationship["after"]["relationship"] == "Mori to Nao / perceived trust -2"
    )
    assert not relationship["before"]
    assert {r["key"] for r in saved if r["removed"]} == {"perspectives/witness", "perspectives/report"}
    assert next(r for r in saved if r["key"] == "events/leave")["depth"] is None
    origin = ok(client.get(target + "/branches"))["origin"]
    ok(client.post(target + "/branches/discard", json={"confirmation": origin["confirmation"]}))
    assert not ok(client.get(path))["children"]
    assert len(ok(client.get(root + "/perspectives?event=tell"))["active"]) == 3
    item = next(r for r in ok(client.get("/api/recovery"))["items"] if r["project_id"] == child)
    ok(client.post("/api/recovery/" + item["id"] + "/restore", json={}))
    assert ok(client.get(path))["children"][0]["id"] == child


def test_release_privacy_and_stale_approval(client, branch, project):
    root, _ch, p = branch
    path = root + "/branches"
    release = ok(client.post("/api/universes", json={"format_version": 1, "name": "Gates"}))["id"]
    link = {"release_id": release}
    token = ok(client.post(root + "/universe/preview", json=link))
    ok(client.put(root + "/universe", json={**link, "confirmation": token["confirmation"]}))
    assert client.post(path + "/preview", json=p).status_code == 409
    p.update(release_id=release)
    preview = ok(client.post(path + "/preview", json=p))
    with Session(engine()) as db:
        pid = project["id"]
        receipt = SourceReceipt(
            scope="book/" + pid, details={"destination": "reading", "family": "fanfiction"}, fingerprint="secret"
        )
        db.add(receipt)
        db.flush()
        db.add(
            ReadingShelf(
                receipt_id=receipt.id,
                revision=1,
                cutoff=1,
                analysis=False,
                transfer=False,
                notes=[{"text": "secret"}],
            )
        )
        db.add(ProjectAccess(project_id=pid, rules={"private": "secret"}))
        db.add(Memory(project_id=pid, content="No fireworks", kind="decision", source="author"))
        db.commit()
    assert client.post(path, json={"proposal": p, "confirmation": preview["confirmation"]}).status_code == 409
    preview = ok(client.post(path + "/preview", json=p))
    child = ok(client.post(path, json={"proposal": p, "confirmation": preview["confirmation"]}))["id"]
    target = "/api/projects/" + child
    origin = ok(client.get(target + "/branches"))["origin"]
    ok(client.post(target + "/branches/detach", json={"confirmation": origin["confirmation"]}))
    assert not ok(client.get(path))["children"]
    assert ok(client.get(target))["universe"]["release_id"] == release
    with Session(engine()) as db:
        assert not db.exec(select(SourceReceipt).where(SourceReceipt.scope == "book/" + child)).all()
        assert db.exec(select(ProjectAccess).where(ProjectAccess.project_id == child)).one().rules == {}
        assert db.exec(select(Memory).where(Memory.project_id == child)).one().content == "No fireworks"
        assert db.exec(select(WorldTimeline).where(WorldTimeline.project_id == child)).one().variant == "main"


def test_chapter_only_and_stale_discard(client, project):
    root = "/api/projects/" + project["id"]
    ch = ok(client.post(root + "/chapters", json={"text": "First"}))
    p = {
        "point": {"chapter": ch["id"]},
        "title": "Copy",
        "revision": 0,
        "perspective_revision": 0,
        "release_id": None,
    }
    token = ok(client.post(root + "/branches/preview", json=p))["confirmation"]
    child = ok(client.post(root + "/branches", json={"proposal": p, "confirmation": token}))["id"]
    target = "/api/projects/" + child
    stamp = ok(client.get(target + "/branches"))["origin"]["confirmation"]
    ok(client.post(target + "/chapters", json={"text": "Second"}))
    assert client.post(target + "/branches/discard", json={"confirmation": stamp}).status_code == 409
    assert ok(client.get(root))["chapter_count"] == 1
