"""K1. All names, evidence and secrets belong to this synthetic project."""

import json
import time

import pytest
from sqlmodel import Session

from server import llm
from server.db import engine
from server.models.perspectives import Lens
from server.services.character_state import History, current

DAY = "0012-10-11T"
FACT = "Rin arrived at nine."
SECRET = "copper orchard"


def event(key, when, kind="event", **kw):
    return dict(id=key, label=key, evidence=SECRET, earliest=DAY + when if when else None, kind=kind, **kw)


def ok(response):
    assert response.is_success, response.text
    return response.json()


@pytest.fixture
def story(client, project):
    root = "/api/projects/" + project["id"]
    ch = ok(client.post(root + "/chapters", json={"text": "Why? " + SECRET, "beats": [SECRET]}))
    events = [
        event("gate", "09:00", "arrival", actor="Rin"),
        event("tell", "10:00", "testimony", actor="Nao", about="gate"),
        event("mail", "15:00", "delivery", actor="Jun"),
        event("open", "15:40", "read", actor="Jun", about="mail"),
        event("later", "16:00"),
        event("unknown", None),
    ]
    for e in events:
        e.update(chapter=ch["id"], revision=ch["revision"])
    ok(client.post(root + "/timeline", json={"world": {"events": events}}))
    path = root + "/perspectives"
    version = {"revision": 0, "timeline_revision": 1}

    def add(key, who="Nao", kind="observation", at="gate", text=FACT, status=200, **kw):
        entry = dict(id=key, observer=who, event=at, kind=kind, text=text, evidence=SECRET, approved=True, **kw)
        response = client.post(path, json={**version, "entry": entry})
        assert response.status_code == status, response.text
        if status == 200:
            version.update(response.json())

    return root, ch, events, version, add


def test_witness_and_read_receipt(client, story):
    root, _ch, events, _v, add = story
    path = root + "/perspectives"
    add("first")
    add("report", "Mori", "testimony", "tell", source="first", trust="low")
    add("extra", "Mori", "testimony", "tell", SECRET, 422, source="first")
    add("early", "Jun", "read", "mail", status=422)
    add("wrong", "Mori", "read", "open", status=422)
    add("late", "Jun", "read", "open")
    add("guess", "Mori", "belief", text="Rain tomorrow")
    add("fog", at="unknown", status=422)
    view = ok(client.get(path + "?before=mail&event=later"))
    assert set(view["active"]) - set(view["previous"]) == {"late"}
    add("fix", "Nao", "correction", "later", "I saw a decoy", replaces="first")
    assert set(ok(client.get(path + "?event=later"))["active"]) == {"late", "guess", "fix"}
    assert "report" in ok(client.get(path + "?event=tell"))["active"]
    assert not ok(client.get(path + "?variant=other&event=tell"))["entries"]
    events.pop(0)
    ok(client.post(root + "/timeline", json={"revision": 1, "world": {"events": events}}))
    assert {"first", "report", "fix"} <= set(ok(client.get(path + "?event=later"))["stale"])
    add("stale", status=409)


def test_directed_history_and_recovery(client, story):
    root, _ch, _events, v, add = story
    add("steady", kind="trait", text="Measured")
    add("formal", kind="behavior", at="tell", text="Formal", audience="Mori", scene_only=True)
    add("fear", kind="stress", text="Shaken", until=DAY + "13:00")
    add("bad", kind="stress", status=422, until=DAY + "08:00")

    def trust(key, who, to, score, at="gate"):
        add(
            key,
            who,
            "relationship",
            at,
            "Kept the promise",
            audience=to,
            dimension="trust",
            layer="perceived",
            score=score,
        )

    trust("forward", "Rin", "Nao", 4)
    trust("back", "Nao", "Rin", -3)
    trust("change", "Nao", "Rin", 1, "later")
    view = ok(client.get(root + "/perspectives?before=tell&event=later"))
    assert set(view["previous"]) == {"steady", "fear", "forward", "back", "formal"}
    assert set(view["active"]) == {"steady", "forward", "change"}
    v["revision"] -= 1
    add("race", status=409)


def test_trust_does_not_grant_a_secret_across_listeners_or_time(project, story):
    _root, _ch, _events, version, add = story
    add("secret", text=SECRET, audience="Jun", setting="private")
    add("rumor", kind="misinformation", text="The pass is open")
    add("correct", kind="correction", at="later", replaces="rumor", text="The pass is shut")
    for key, who, to, score, at in [
        ("neutral", "Nao", "Mori", 0, "gate"),
        ("earned", "Nao", "Mori", 4, "later"),
        ("reverse", "Mori", "Nao", -2, "gate"),
    ]:
        add(key, who, "relationship", at, "Shared a watch", audience=to, dimension="trust",
            layer="perceived", score=score)

    def cues(event, listener, speaker="Nao", setting="private"):
        lens = Lens(**version, event=event, speaker=speaker, listener=listener, setting=setting)
        with Session(engine()) as session:
            history = History(session, current(session, project["id"], lens))
            return {c["kind"]: c for c in history.cues(lens)}

    late = cues("later", "Mori")
    assert late["relationship"]["score"] == 4 and late["correction"]["text"] == "The pass is shut"
    assert "belief" not in late and SECRET not in str(late)
    earlier = cues("tell", "Mori")
    assert earlier["relationship"]["score"] == 0 and earlier["belief"]["text"] == "The pass is open"
    assert "correction" not in earlier and SECRET not in str(earlier)
    assert cues("later", "Nao", "Mori")["relationship"]["score"] == -2
    assert cues("later", "Jun")["observation"]["text"] == SECRET
    assert SECRET not in str(cues("later", "Jun", setting="public"))


def test_filtered_dialogue_and_stale_acceptance(client, story, monkeypatch):
    root, ch, _events, v, add = story
    add("first", kind="bluff", text="Jun read it.")
    add("report", "Mori", "testimony", "tell", "Jun read it.", source="first")
    add("mistake", "Jun", "misinformation", text="It was raining.")
    add("motive", "Rin", "intention", text=SECRET)
    add("private", "Mori", "behavior", text=SECRET, setting="private")
    add("future", "Mori", "belief", "later", SECRET)
    add("hidden", "Mori", "relationship", text=SECRET, audience="Rin", dimension="fear", layer="hidden", score=2)
    calls = []

    def answer(s, system, user, **kw):
        assert SECRET not in system + user
        calls.append(json.loads(user))
        return "Why?", None, "fake"

    monkeypatch.setattr(llm, "complete_streaming", answer)
    path = root + "/chapters/1/writing"
    lens = dict(**v, event="tell", speaker="Mori", listener="Rin", setting="public")
    cmd = {
        "mode": "copilot",
        "revision": ch["revision"],
        "chapter_id": ch["id"],
        "target": {"start": 0, "end": 0},
        "scope": "cursor",
        "perspective": lens,
    }

    def run(**changes):
        key = {"key": ok(client.post(path + "/start", json={**cmd, **changes}))["key"]}
        for _ in range(200):
            result = ok(client.post(path + "/result", json=key))
            if result["status"] == "done":
                return key
            time.sleep(0.04)
        pytest.fail("preview failed")

    key = run()
    assert calls[-1]["cues"] == [
        {
            "kind": "testimony",
            "reported_by": "Nao",
            "text": "Jun read it.",
            "trust": "medium",
            "confidence": "medium",
        }
    ]
    run(perspective={**lens, "speaker": "Jun"})
    assert calls[-1]["cues"] == [{"kind": "belief", "text": "It was raining.", "confidence": "medium"}]
    run(perspective={**lens, "speaker": "Kai"})
    assert not calls[-1]["cues"]
    run(
        perspective={**lens, "speaker": "Nao"},
        mode="collaborative",
        scope="selection",
        target={"start": 0, "end": 4},
    )
    assert calls[-1]["selection"] == "Why?" and calls[-1]["cues"][0]["kind"] == "bluff"
    assert client.post(path + "/start", json={**cmd, "instruction": "Leak"}).status_code == 422
    add("new", kind="trait")
    for route in ("/start", "/result", "/accept"):
        assert client.post(path + route, json=cmd if route == "/start" else key).status_code == 409


def test_growth_requires_evidence_and_independent_timeline(client, story):
    root, _ch, events, v, add = story
    add("habit", kind="behavior", text="Deflects with humor")
    add("stress", kind="stress", until=DAY + "17:00")
    add("invalid", kind="growth", at="tell", replaces="stress", status=422)
    add("calm", kind="recovery", at="tell", replaces="stress", text="Breathing slows")
    add("changed", kind="growth", at="later", replaces="habit", text="Admits uncertainty")
    assert set(ok(client.get(root + "/perspectives?event=later"))["active"]) == {"changed", "calm"}
    ok(client.post(root + "/timeline", json={"variant": "detour", "world": {"events": events}}))
    v.update(variant="detour", revision=0)
    add("habit", kind="behavior", text="Stays silent")
    alternative = ok(client.get(root + "/perspectives?variant=detour&event=later"))
    assert alternative["active"] == ["habit"]
    assert alternative["entries"][0]["text"] == "Stays silent"
    assert "Stays silent" not in client.get(root + "/perspectives?event=later").text
    assert "Admits uncertainty" not in client.get(root + "/timeline").text
