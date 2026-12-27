"""Review coverage, stale work, independent triggers, isolation and creative control."""

import pytest
from sqlmodel import Session

from scripts.eval.suites.writing_quality import run
from server.db import engine
from server.models import Chapter, ChapterVersion, CodexEntry, PlotThread
from server.services import review_schedule as review
from server.services.span_origins import single


def ok(r):
    assert r.is_success, r.text
    return r.json()


@pytest.fixture
def book(client, project):
    pid = project["id"]
    root = "/api/projects/" + pid
    ch = ok(client.post(root + "/chapters", json={"text": 'Kai used Mist.\n\n"Please, sir!"\n\n***\n\n"Hi!"'}))
    with Session(engine()) as s:
        s.add(CodexEntry(project_id=pid, name="Kai", kind="character", facts={"abilities": ["Mist"]}))
        s.add(PlotThread(project_id=pid, name="Bell", target_chapter=1))
        s.commit()
    return root + "/manuscript-review", ch, pid


def save(client, path, keys, triggers=("manual",), turns=()):
    data = ok(client.get(path))
    for key, r in data["rules"].items():
        r.update(enabled=key in keys, triggers=list(triggers))
    ok(
        client.post(
            path + "/configure", json={"serial": data["serial"], "rules": data["rules"], "turns": list(turns)}
        )
    )


def check(client, path, trigger="manual", **kw):
    return ok(client.post(path + "/run", json={"trigger": trigger, **kw}))


def test_w1_preview_is_ephemeral_and_same_detection(client, book):
    path, ch, _ = book
    assert run(None)["summary"] == {"passed": 6, "total": 6}
    save(client, path, ["continuity"], ["manual", "preview"])
    current = check(client, path)
    args = {
        "chapter": ch["id"],
        "revision": ch["revision"],
        "proposal": "Kai used Thunder.",
        "end": len(ch["text"]),
    }
    result = check(client, path, "preview", **args)
    assert "approved ability" in str(result)
    assert ok(client.get(path))["report"] == current
    assert "approved ability" not in str(current)
    with Session(engine()) as db:
        row = db.get(Chapter, ch["id"])
        assert row.text == ch["text"]
        row.text = args["proposal"]
        row.revision += 1
        db.add(row)
        db.commit()
    assert ok(client.get(path))["stale"]
    assert "approved ability" in str(check(client, path))
    assert client.post(path + "/run", json={**args, "trigger": "preview"}).status_code == 409


def test_background_scene_and_failed_pass(client, book, monkeypatch):
    path, ch, _ = book
    save(
        client, path, ["setup", "dialogue"], ["background", "scheduled", "scene", "manual", "chapter", "realtime"]
    )
    result = check(client, path, "background")
    assert "Bell" in str(result) and "payoff" in result["skipped"] and not result["complete"]
    assert not check(client, path, "background")["ran"]
    assert not check(client, path, "realtime")["ran"]
    assert check(client, path, "scheduled")["ran"]
    assert not check(client, path, "scheduled")["ran"]
    for trigger in ("scene", "chapter"):
        assert check(client, path, trigger, chapter=ch["id"], revision=ch["revision"], scene=2)["ran"]
    monkeypatch.setattr(review.Snapshot, "check", lambda *a: 1 / 0)
    failed = check(client, path)
    assert not failed["complete"] and failed["checks"]["dialogue"]["failed"]
    assert failed["checks"]["setup"]["skipped"][0]["chapter"] == 1


def test_voices_and_blind_preference(client, book):
    path, ch, _ = book
    a = {
        "speaker": "Kai",
        "listener": "Captain",
        "era": "Before",
        "chapter": ch["id"],
        "revision": ch["revision"],
        "paragraph": 2,
        "setting": "public",
        "baseline": True,
    }
    b = {
        **a,
        "listener": "Friend",
        "era": "After",
        "paragraph": 4,
        "setting": "private",
        "intent": "Bluff",
        "baseline": False,
    }
    save(client, path, ["dialogue"], turns=[a, b])
    report = check(client, path)
    first, second = report["checks"]["dialogue"]["turns"]
    assert first["formal"] == 2 and second["formal"] == 0
    assert not report["checks"]["dialogue"]["findings"]
    with Session(engine()) as s:
        for text in ["Training alone.", "A private lesson."]:
            s.add(ChapterVersion(chapter_id=ch["id"], kind="snapshot", text=text))
        s.commit()
    url = path + "/blind/" + ch["id"]
    versions = ok(client.get(url))
    assert all(set(v) == {"id", "text"} for v in versions)
    args = {
        "versions": [v["id"] for v in versions],
        "preference": "B",
        "reason": "Convincing grief",
        "edits": "Trim ending",
    }
    ok(client.post(url, json=args))
    data = ok(client.get(path))
    assert data["report"] == report and data["choices"][0]["edits"] == "Trim ending"


def test_anonymous_scores_reveal_only_recorded_origins_after_vote(client, book):
    path, ch, _ = book
    url = path + "/blind/" + ch["id"]
    origins = {"First.": "human", "Second.": "ai-assisted"}
    with Session(engine()) as session:
        for text, origin in origins.items():
            session.add(ChapterVersion(chapter_id=ch["id"], text=text, origins=single(text, origin, "private-id"),
                                       model="private-model", produced_by="agent:private-id"))
        session.commit()
    pair = ok(client.get(url))
    assert len(pair) == 2 and all(set(v) == {"id", "text"} for v in pair)
    vote = {
        "versions": [v["id"] for v in pair], "preference": "tie", "reason": "Both are clear.",
        "criteria": {"voice": "A", "pacing": "B", "payoff": "tie"}, "edits": "Shorten opening.",
        "setting": "public", "phase": "before", "false_alarms": 0, "editing_seconds": 12,
    }
    for bad in ({"editing_seconds": -1}, {"false_alarms": -1}, {"criteria": {"unknown": "A"}},
                {"criteria": {"voice": "unknown"}}, {"origins": [["human"], ["human"]]}):
        assert client.post(url, json=vote | bad).status_code == 422
    assert client.post(url, json=vote | {"versions": [pair[0]["id"]] * 2}).status_code == 409
    assert not ok(client.get(path))["choices"]
    saved = ok(client.post(url, json=vote))
    assert saved["origins"] == [[origins[v["text"]]] for v in pair]
    assert all(saved[k] == v for k, v in vote.items())
    assert "private-" not in str(saved)
    assert ok(client.get(path))["choices"] == [saved]
    with Session(engine()) as session:
        assert session.get(Chapter, ch["id"]).text == ch["text"]


def test_dialogue_intent_tracks_unchanged_paragraphs_only(client, book):
    path, _, pid = book
    text = 'A pause.\n\n***\n\n"As you know, the tide is turning."'
    ch = ok(client.post(f"/api/projects/{pid}/chapters", json={"text": text}))
    target = {"chapter": ch["id"], "revision": ch["revision"]}
    turn = {**target, "paragraph": 3, "speaker": "Rin", "listener": "Jun", "setting": "private",
            "era": "Autumn", "intent": "Deliberate reminder"}
    save(client, path, ["dialogue"], ["chapter", "scene", "preview"], [turn])
    for trigger, extra in [("chapter", {}), ("scene", {"scene": 2}),
                           ("preview", {"start": 0, "end": 1, "proposal": "One"})]:
        result = check(client, path, trigger, **target, **extra)
        dialogue = result["checks"]["dialogue"]
        assert not result["complete"] and not dialogue["failed"] and not dialogue["findings"]
    changed = check(client, path, "preview", **target, start=text.index("tide"),
                    end=text.index("tide") + 4, proposal="wind")
    assert "exposition" in str(changed)
    assert ok(client.get(f"/api/projects/{pid}/chapters/2"))["text"] == text


def test_stale_work_discarded_and_empty_range(client, book, monkeypatch):
    path, ch, pid = book
    ok(client.post("/api/projects/" + pid + "/chapters", json={"text": ""}))
    save(client, path, ["emotion"])
    assert check(client, path)["checks"]["emotion"]["skipped"][0]["chapter"] == 2
    original = review.Snapshot.check

    def race(*args):
        result = original(*args)
        with Session(engine()) as s:
            row = s.get(Chapter, ch["id"])
            row.revision += 1
            s.add(row)
            s.commit()
        return result

    monkeypatch.setattr(review.Snapshot, "check", race)
    assert client.post(path + "/run", json={"trigger": "manual"}).status_code == 409
    assert ok(client.get(path))["report"] is None


def test_intentional_scene_survives_book_check_and_unknown_work_is_partial(client, book):
    path, _, pid = book
    root = "/api/projects/" + pid
    prose = "We waited by the old gate. " * 45
    sample = ok(client.post(root + "/voice/samples", json={"text": prose, "title": "Baseline"}))
    layer = ok(
        client.post(
            root + "/voice/scopes",
            json={
                "revision": 0,
                "settings": {
                    "scope": "project",
                    "name": "Quiet",
                    "language": "en",
                    "examples": [{"sample": sample["id"]}],
                },
            },
        )
    )
    target = ok(client.post(root + "/chapters", json={"text": prose + "\n\n***\n\n" + '"No!"\n' * 600}))
    save(client, path, ["style"])
    assert check(client, path)["checks"]["style"]["findings"]
    ok(
        client.post(
            root + "/voice/scopes/" + layer["id"] + "/exception",
            json={
                "revision": 1,
                "passage": {"chapter": target["id"], "revision": target["revision"], "unit": "scene", "index": 1},
                "reason": "Deliberate staccato",
            },
        )
    )
    checked = check(client, path)["checks"]["style"]
    assert checked["covered"] == [2] and not checked["findings"] and not checked["failed"]


def test_disabled_check_and_annotation_intent(client, book):
    path, _, pid = book
    root = "/api/projects/" + pid
    ch = ok(client.post(root + "/chapters", json={"text": '"As you know, I have always lived here."'}))
    turn = {
        "chapter": ch["id"],
        "revision": ch["revision"],
        "paragraph": 1,
        "speaker": "Rin",
        "listener": "Kai",
        "setting": "public",
        "era": "Summer",
        "intent": "Deliberate reminder",
    }
    save(client, path, ["dialogue"], turns=[turn])
    assert not check(client, path)["checks"]["dialogue"]["findings"]
    save(client, path, ["dialogue", "pacing"])
    report = check(client, path)
    assert report["checks"]["dialogue"]["findings"] and "pacing" in report["checks"]
    save(client, path, ["pacing"])
    assert "dialogue" not in check(client, path)["checks"]
