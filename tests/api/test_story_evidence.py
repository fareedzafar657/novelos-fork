"""Story assertions stay inside their book. Only synthetic evidence is used here."""

import io
import zipfile

import pytest
from sqlmodel import Session
from test_release_policy import FACT, approve, ok, publish, setup, source, submit
from test_universe_membership import change

from server.agents import context
from server.db import engine
from server.importer.backup import build_backup
from server.models import Chapter
from server.services import story_evidence as story


def root(project):
    return "/api/projects/" + project["id"]


def board(client, url):
    res = client.get(url + "/story")
    assert res.headers["cache-control"] == "no-store"
    return ok(res)


def send(client, url, action, **fields):
    token = fields.pop("confirmation", None) or board(client, url)["confirmation"]
    return client.put(url + "/story", json={"action": action, "confirmation": token,
                                            "reason": "Reviewed the text", **fields})


def create(client, url, text, refs, **fields):
    data = {"content": text, "explanation": "Check the scenes", **fields}
    result = ok(send(client, url, "create", refs=refs, candidate=data))
    return next(r for r in result["items"] if r["content"] == text)


def passage(client, url, text, quote):
    ch = ok(client.post(url + "/chapters", json={"text": text}))
    return {"chapter": ch["id"], "revision": ch["revision"], "quote": quote}


def recall(client, url, **fields):
    return [m["content"] for m in ok(client.post(url + "/memory/recall", json={"query": "bridge", **fields}))]


def test_two_references_independent_revision_and_loss(client, project):
    url = root(project)
    a = passage(client, url, "Arrival.\n***\nThe bridge fell.", "The bridge fell.")
    b = passage(client, url, "The road is cut.", "The road is cut.")
    item = create(client, url, "No bridge crossing", [a, b], time=2, conclusion="inferred", confidence=85)
    assert item["refs"][0]["scene"] == 2 and not recall(client, url)
    state = ok(send(client, url, "approve", id=item["id"]))
    mid = state["items"][0]["memory"]
    assert not recall(client, url, as_of=1)
    assert "85%" in recall(client, url, as_of=2)[0]
    ok(client.patch(url + "/memory/" + mid, json={"pinned": True}))
    assert client.patch(url + "/memory/" + mid, json={"content": "Invented"}).status_code == 409
    ok(client.patch(url + "/chapters/1", json={"text": "A different arrival."}))
    assert send(client, url, "reject", id=item["id"], confirmation=state["confirmation"]).status_code == 409
    view = board(client, url)
    assert view["queue"] == [item["id"]] and view["items"][0]["checks"] == [False, True]
    assert "No bridge" in recall(client, url)[0]
    ok(client.patch(url + "/chapters/1", json={"text": "Arrival.\n***\nThe bridge fell."}))
    assert board(client, url)["items"][0]["checks"] == [False, True]
    client.delete(url + "/chapters/2").raise_for_status()
    assert board(client, url)["items"][0]["state"] == "unsupported"
    assert not recall(client, url) and not ok(client.get(url + "/memory"))
    with Session(engine()) as s:
        assert not context.author_rulings(s, project["id"], None)
        with zipfile.ZipFile(io.BytesIO(build_backup(s, project["id"]))) as z:
            assert b"No bridge crossing" not in z.read("book.json")


def test_question_uses_current_release_only(client, project):
    url = root(project)
    lib, sources = setup(client)
    item = create(client, url, "Which Arch?", [], category="question")
    assert item["state"] == "unknown"
    rid = source(client, sources, "Atlas")
    claim = submit(client, lib, rid)
    approve(client, lib, claim)
    version = publish(client, lib)
    assert not board(client, url)["items"][0]["matches"]
    change(client, project, version)
    view = board(client, url)
    assert view["items"][0]["state"] == "reassess"
    assert not recall(client, url)
    ok(send(client, url, "attach", id=item["id"], refs=[{"fact": claim["fact"]}]))
    answered = ok(send(client, url, "approve", id=item["id"], conclusion="verified",
                       answer="East Arch", confidence=98))
    assert not answered["queue"] and recall(client, url) == ["East Arch"]
    assert answered["items"][0]["history"][0]["content"] == "Which Arch?"
    client.post(sources + "/" + rid + "/remove").raise_for_status()
    assert not recall(client, url)
    assert board(client, url)["items"][0]["state"] == "unsupported"


def test_rejected_idea_never_promoted_by_another_writer(client, project):
    url = root(project)
    lib, _ = setup(client)
    idea = create(client, url, "Glass Flight", [], category="idea")
    assert send(client, url, "approve", id=idea["id"]).status_code == 422
    ok(send(client, url, "reject", id=idea["id"]))
    assert send(client, url, "approve", id=idea["id"]).status_code == 409
    ref = passage(client, url, "Glass Flight", "Glass Flight")
    with Session(engine()) as s:
        ch = s.get(Chapter, ref["chapter"])
        row = story.capture(s, project["id"], "Glass Flight", "draft", "chapter:1", 1,
                            [story.passage(ch, "Glass Flight")], approved=True)
        assert row.data["decision"] == "pending" and not row.memory_id
        s.commit()
    assert not recall(client, url)
    assert not ok(client.get(lib))["claims"]
    assert client.post(lib + "/claims", json={**FACT, "receipt": idea["id"]}).status_code == 404


@pytest.mark.parametrize("scope", [{"branch": "other"}, {"perspective": "Rin"}])
def test_branch_and_book_isolation(client, project, scope):
    url = root(project)
    other = root(ok(client.post("/api/projects", json={"title": "B"})))
    ref = passage(client, url, "Private observation", "Private observation")
    row = create(client, url, "Secret", [ref], **scope)
    ok(send(client, url, "approve", id=row["id"]))
    assert send(client, other, "reject", id=row["id"]).status_code == 404
    assert send(client, other, "create", candidate={"content": "Secret", "explanation": "checked"},
                refs=[ref]).status_code == 409
    assert not recall(client, url) and not board(client, other)["items"]


def test_local_scan_and_dependency(client, project):
    url = root(project)
    ok(send(client, url, "settings", settings={"watch": ["bridge"], "automatic": ["passage", "reflection"]}))
    passage(client, url, "The bridge fell.\nSecond paragraph.", "The bridge fell.")
    row, = board(client, url)["items"]
    assert row["origin"] == "passage" and row["memory"]
    ok(client.patch(url + "/chapters/1", json={"text": "Intro.\nThe bridge fell."}))
    assert recall(client, url) == ["The bridge fell."]
    with Session(engine()) as s:
        story.capture(s, project["id"], "A detour", "reflection", "reflection:chapter:1", 1,
                      row["refs"], kind="reflection", depends=[row["memory"]])
        s.commit()
    assert len(recall(client, url)) == 2
    ok(send(client, url, "reject", id=row["id"]))
    assert not recall(client, url)
    assert {i["state"] for i in board(client, url)["items"]} == {"rejected", "unsupported"}


def test_watch_questions_do_not_become_facts_and_indirect_is_labelled(client, project):
    url = root(project)
    ok(send(client, url, "settings", settings={"watch": ["Arch"], "automatic": ["passage"], "fallback": "abstain"}))
    passage(client, url, "Which Arch?", "Which Arch?")
    question, = board(client, url)["items"]
    assert question["state"] == "unknown" and question["fallback"] == "Leave this unanswered."
    assert not recall(client, url)
    lib, sources = setup(client)
    wiki = source(client, sources, "Reference", "wiki")
    indirect = submit(client, lib, wiki, unseen="Guide")
    approve(client, lib, indirect)
    change(client, project, publish(client, lib))
    item = create(client, url, "East Arch", [{"fact": indirect["fact"]}])
    assert send(client, url, "approve", id=item["id"]).status_code == 422
    ok(send(client, url, "approve", id=item["id"], conclusion="estimated", confidence=55))
    assert recall(client, url) == ["[estimated, 55%] East Arch"]


def test_explicit_removal_reapproval_and_author_ruling(client, project):
    url = root(project)
    first = passage(client, url, "First passage", "First passage")
    second = passage(client, url, "Second passage", "Second passage")
    item = create(client, url, "Bridge", [first, second])
    ok(send(client, url, "approve", id=item["id"]))
    ok(send(client, url, "remove", id=item["id"], index=0))
    assert recall(client, url) == ["Bridge"]
    ok(send(client, url, "remove", id=item["id"], index=0))
    assert not recall(client, url)
    ok(send(client, url, "attach", id=item["id"], refs=[second]))
    assert not recall(client, url)
    ok(send(client, url, "approve", id=item["id"], conclusion="verified", answer="Revised bridge"))
    assert recall(client, url) == ["Revised bridge"]
    ruling = create(client, url, "Bridge exists in this book", [], category="ruling", time=3)
    ok(send(client, url, "approve", id=ruling["id"]))
    with Session(engine()) as s:
        assert not context.author_rulings(s, project["id"], None, 2)
        assert context.author_rulings(s, project["id"], None, 3)[0].content == ruling["content"]
