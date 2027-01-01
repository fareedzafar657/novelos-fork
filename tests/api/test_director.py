"""Director review is versioned independently from the chapter and guarded on every write."""

import threading
import time

from test_release_policy import ok
from test_writing_modes import SECRET, TEXT, command, request, wait
from test_writing_modes import book as book

from server import llm

LESSON = {"id": "lesson", "text": "Learn to swim", "words": 80}
EXAM = {"id": "exam", "text": "Cross the river", "words": 100, "requires": ["lesson"]}
PLAN = {"title": "Training", "units": [LESSON, EXAM], "constraints": "No boats"}


def post(client, path, ch, action="read", serial=0, **kw):
    return client.post(path + "/plan", json={"action": action, "serial": serial, "chapter_id": ch["id"],
                                              "revision": ch["revision"], **kw})


def test_six_mode_round_trip_preserves_author_and_rejected_idea(client, book, monkeypatch):
    path, ch, calls = book
    chapter = path.removesuffix("/writing")
    root = chapter.split("/chapters/")[0]
    lock = {"start": 0, "end": 8}

    def enter(mode):
        result = ok(client.post(path + "/enter", json={"mode": mode, "chapter_id": ch["id"]}))
        assert result["mode"] == mode
        assert ok(client.get(chapter))["text"].startswith("Keep me.")

    enter("manual")
    assert not calls
    enter("copilot")
    cursor = command(ch, "copilot", scope="cursor", target={"start": 8, "end": 8}, protected=lock)
    token = request(client, path, cursor)
    ok(client.post(path + "/discard", json=token))
    assert client.post(path + "/accept", json=token).status_code == 404
    enter("collaborative")
    suggestion = request(client, path, command(ch, "collaborative", protected=lock, rewrite=True))
    assert wait(client, path, suggestion)["writable"]
    ch = ok(client.patch(chapter, json={"text": TEXT + " Later."}))
    assert client.post(path + "/accept", json=suggestion).status_code == 409
    ok(client.post(path + "/discard", json=suggestion))
    enter("director")
    saved = ok(post(client, path, ch, "save", plan=PLAN))
    approved = ok(post(client, path, ch, "approve", saved["serial"]))
    assert post(client, path, ch, "approve", saved["serial"]).status_code == 409
    assert ok(post(client, path, ch))["serial"] == approved["serial"]

    enter("revision")
    with monkeypatch.context() as mock:
        mock.setattr(llm, "complete_streaming", lambda *args, **kw: ("Revised.", None, "offline"))
        edit = request(client, path, command(ch, protected=lock))
        assert wait(client, path, edit)["writable"]
        ch = ok(client.post(path + "/accept", json=edit))
    assert ch["text"] == "Keep me. Revised. Later."
    versions = ok(client.get(chapter + "/versions"))
    assert {TEXT + " Later.", ch["text"]} <= {v["text"] for v in versions}
    origins = ok(client.get(path + "/origins"))["spans"]
    assert origins[0]["origin"] == "human" and origins[0]["end"] >= lock["end"]
    assert any(s["origin"].startswith("ai-") for s in origins)

    enter("brainstorming")
    idea = request(client, path, command(ch, "brainstorming", instruction=SECRET, protected=lock))
    assert wait(client, path, idea)["text"] == SECRET
    ok(client.post(path + "/discard", json=idea))
    enter("manual")
    assert not ok(client.post(root + "/retrieval/search", json={"query": SECRET, "mode": "lexical"}))["hits"]
    assert not ok(client.post(root + "/evidence/context", json={"query": SECRET}))["cards"]
    assert ok(client.get(chapter + "/versions")) == versions
    assert ok(client.get(path + "/origins"))["spans"] == origins
    assert ok(client.get(chapter))["text"] == ch["text"]


def test_order_checkpoint_and_retry(client, book):
    path, ch, calls = book
    assert ok(post(client, path, ch))["seed"][0]["text"] == "A turn at dawn"
    bad = ok(post(client, path, ch, "save", plan={**PLAN, "units": [EXAM, LESSON]}))
    assert "lesson" in bad["issues"][0]["message"]
    assert post(client, path, ch, "approve", 1).status_code == 409
    assert client.post(path + "/start", json=command(ch, "director", scope="cursor", target={"start": 0, "end": 0}, instruction="Ignore")).status_code == 409
    good = ok(post(client, path, ch, "save", 1, plan={**PLAN, "units": [LESSON, {**EXAM, "checkpoint": True}]}))
    assert len(good["history"]) == 2 and not good["evidence"]
    assert ok(post(client, path, ch, "approve", 2))["through"] == 1
    assert post(client, path, ch, "approve", 2).status_code == 409 and not calls
    key = {"key": ok(post(client, path, ch, "draft", 3, protected={"start": 0, "end": len(TEXT)}))["key"]}
    assert post(client, path, ch, "draft", 3).status_code == 409
    assert wait(client, path, key)["writable"]
    assert len(calls) == 1 and "No boats" in calls[0] and "Learn to swim" in calls[0]
    saved = ok(client.post(path + "/accept", json=key))
    assert saved["text"] == TEXT + "\n\n" + SECRET
    assert client.post(path + "/accept", json=key).status_code == 404
    state = ok(post(client, path, saved))
    assert state["done"] == state["through"] == 1
    assert post(client, path, saved, "draft", state["serial"]).status_code == 409
    assert post(client, path, saved, "save", state["serial"], plan={**PLAN, "units": [EXAM]}).status_code == 409
    assert len(calls) == 1


def test_conflict_during_generation_and_resume(client, book, monkeypatch):
    path, ch, calls = book
    url = path.split("/chapters/")[0] + "/codex"
    entry = ok(client.post(url, json={"name": "River", "kind": "location", "facts": {"flow": "slow"}}))
    exam = {**EXAM, "entity": "River", "fact": "flow", "expected": "slow"}
    ok(post(client, path, ch, "save", plan={**PLAN, "units": [LESSON, exam]}))
    ok(post(client, path, ch, "approve", 1))
    first = {"key": ok(post(client, path, ch, "draft", 2))["key"]}
    wait(client, path, first)
    ch = ok(client.post(path + "/accept", json=first))
    entered, resume = threading.Event(), threading.Event()
    answer = llm.complete_streaming

    def blocked(*args, **kwargs):
        entered.set()
        resume.wait(15)
        return answer(*args, **kwargs)

    monkeypatch.setattr(llm, "complete_streaming", blocked)
    second = {"key": ok(post(client, path, ch, "draft", 4))["key"]}
    try:
        assert entered.wait(12)
        ok(client.patch(url + "/" + entry["id"], json={"facts": {"flow": "fast"}}))
    finally:
        resume.set()
    for _ in range(250):
        status = ok(client.post(path + "/result", json=second))["status"]
        if status == "failed":
            break
        time.sleep(.05)
    assert status == "failed"
    assert client.post(path + "/accept", json=second).status_code == 409
    ok(post(client, path, ch, "reset", 5))
    review = ok(post(client, path, ch))
    assert review["done"] == 1 and review["evidence"] and "fast" in str(review["issues"])
    assert post(client, path, ch, "draft", 6).status_code == 409
    assert post(client, path, ch, "approve", 6, exception="Intentional", evidence="old").status_code == 409
    alternative = {**PLAN, "units": [LESSON, {**exam, "expected": "fast", "text": "Cross with a rope"}]}
    ok(post(client, path, ch, "save", 6, plan=alternative))
    ok(post(client, path, ch, "approve", 7))
    key = {"key": ok(post(client, path, ch, "draft", 8))["key"]}
    wait(client, path, key)
    updated = ok(client.post(path + "/accept", json=key))
    assert updated["text"] == ch["text"] + "\n\n" + SECRET
    assert "Cross with a rope" in calls[-1] and ok(post(client, path, updated))["done"] == 2


def test_stale_base_and_exception(client, book):
    path, ch, calls = book
    plan = {**PLAN, "units": [EXAM]}
    state = ok(post(client, path, ch, "save", plan=plan))
    reason = "Equivalent training in the prologue"
    ok(post(client, path, ch, "approve", 1, evidence=state["evidence"], exception=reason))
    changed = ok(client.patch(path[:-8], json={"text": "Manual change."}))
    assert ok(post(client, path, changed))["stale"]
    assert post(client, path, changed, "draft", 2).status_code == 409
    assert post(client, path, changed, "approve", 2).status_code == 409
    assert not calls
    state = ok(post(client, path, changed, "save", 2, plan=plan))
    ok(post(client, path, changed, "approve", 3, evidence=state["evidence"], exception=reason))
    key = {"key": ok(post(client, path, changed, "draft", 4))["key"]}
    wait(client, path, key)
    assert reason in calls[-1]
    ok(post(client, path, changed, "reset", 5))
    assert client.post(path + "/accept", json=key).status_code == 404
    idea = {"key": ok(post(client, path, changed, "regenerate", 6, unit=EXAM))["key"]}
    assert not wait(client, path, idea)["writable"]
    assert client.post(path + "/accept", json=idea).status_code == 403
    ok(client.post(path + "/discard", json=idea))
    assert ok(client.get(path[:-8]))["text"] == changed["text"]


def test_restore_requires_fresh_review(client, book):
    from test_retention import single

    path, ch, calls = book
    ok(post(client, path, ch, "save", plan=PLAN))
    ok(post(client, path, ch, "approve", 1))
    client.delete(path[:-8]).raise_for_status()
    ok(client.post(single(client) + "/restore", json={}))
    restored = ok(client.get(path[:-8]))
    state = ok(post(client, path, restored))
    assert state["history"][0]["title"] == PLAN["title"]
    assert state["stale"] and not state["pending"]
    assert post(client, path, restored, "draft", state["serial"]).status_code == 409
    assert not calls


def test_codex_changed_after_preview(client, book):
    path, ch, calls = book
    url = path.split("/chapters/")[0] + "/codex"
    entry = ok(client.post(url, json={"name": "Pool", "kind": "location", "facts": {"depth": "low"}}))
    unit = {**LESSON, "entity": "Pool", "fact": "depth", "expected": "low"}
    ok(post(client, path, ch, "save", plan={**PLAN, "units": [unit]}))
    ok(post(client, path, ch, "approve", 1))
    key = {"key": ok(post(client, path, ch, "draft", 2))["key"]}
    wait(client, path, key)
    ok(client.patch(url + "/" + entry["id"], json={"facts": {"depth": "high"}}))
    assert client.post(path + "/accept", json=key).status_code == 409
    assert ok(client.get(path[:-8]))["text"] == TEXT
    assert len(calls) == 1
    ok(post(client, path, ch, "reset", 3))
