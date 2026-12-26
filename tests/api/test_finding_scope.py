"""Author review against synthetic pilot records only."""

import json

from sqlmodel import Session
from test_audience_scope import Book
from test_language_profiles import unit
from test_release_policy import approve, link, ok, publish, setup, source, submit
from test_story_evidence import create, send

from server.db import engine
from server.models import ChapterVersion


def ask(client, path, query, **fields):
    return ok(client.post(path + "/context", json={"query": query, **fields}))


def anchor(client, path, text):
    ch = ok(client.post(path.removesuffix("/evidence") + "/chapters", json={"text": text}))
    return {"number": ch["number"], "revision": ch["revision"], "start": 0, "quote": text}


def test_pilot_questions_and_passages(client):
    url, root = setup(client)
    guide = source(client, root, "Guide G1")
    rule = submit(client, url, guide, subject="Lantern Thread", aliases=["Light Line"],
                  attribute="condition", value="The user must touch that lamp.")
    people = [submit(client, url, guide, subject=name, aliases=["Vale"]) for name in ("Rin", "Kai")]
    a = submit(client, url, guide, subject="Signal", value="Before dusk")
    b = submit(client, url, source(client, root, "Second edition"), subject="Signal", value="After dusk")
    wiki = source(client, root, "W1", "wiki")
    copies = [submit(client, url, wiki, subject="Signal", value="Before dusk", copied_from=a["id"])]
    fan = submit(client, url, wiki, subject="Signal", value="Always midnight", basis="fanon")
    approve(client, url, rule, *people, a, b, *copies, fan)
    release = publish(client, url)
    path, other = (link(client, name, release) for name in ("A", "B"))
    assert ask(client, path, "What did Vale do?")["ambiguity"] == ["Kai", "Rin"]
    assert ask(client, path, "Light Line")["cards"][0]["citations"][0]["id"] == rule["id"]
    cards = ask(client, path, "Signal")["cards"]
    assert [c["view"] for c in cards] == ["Canon", "Fanon"]
    assert cards[0]["status"] == "disputed" and "origins: 2" in cards[0]["reason"]
    assert "midnight" not in json.dumps(cards[0])
    assert "p. 9" in cards[0]["citations"][0]["locator"]
    for query in ("Registration age", "Detour Reed Step training"):
        result = ask(client, path, query)
        assert not result["cards"] and "unknown" in str(result["gaps"])
    clean = anchor(client, path, "With both hands bound, Rin completed Lantern Thread.")
    assert not ask(client, path, "Light Line", anchor=clean)["findings"]
    text = "With both hands bound, Rin completed Lantern Thread without touching the lamp."
    bad = anchor(client, path, text)
    second = anchor(client, other, text)
    inquiry = {"query": "Light Line", "anchor": bad}
    finding = ask(client, path, **inquiry)["findings"][0]
    assert finding["severity"] == "critical"
    body = {"inquiry": inquiry, "finding": finding["id"], "confirmation": finding["confirmation"],
            "action": "exception", "reason": "A special variant", "scope": "scene"}
    for _ in range(2):
        updated = ok(client.post(path + "/review", json=body))["findings"][0]
        assert updated["decision"]["action"] == "exception" and len(updated["history"]) == 1
    assert not ask(client, other, "Light Line", anchor=second)["findings"][0]["decision"]
    assert client.post(path + "/review", json=dict(body, action="appeal")).status_code == 409
    for action in ["revoke", "appeal", "dismiss", "revoke"]:
        updated = ok(client.post(path + "/review", json=dict(
            body, action=action, confirmation=updated["confirmation"])))["findings"][0]
    assert not updated["decision"] and len(updated["history"]) == 5
    ok(client.patch(path.removesuffix("/evidence") + "/chapters/2", json={"text": "Earlier. " + text}))
    assert client.post(path + "/review", json=body).status_code == 409
    assert client.post(path + "/context", json=inquiry).status_code == 409


def test_flashback_and_mandatory_rules(client, project):
    book = Book(client, project)
    path = book.path + "/evidence"
    scene = anchor(client, path, "What can Mori say at the confrontation?")
    known = book.memory("Mori saw the arrival")
    secret = book.memory("Mori learns the SECRET motive", pinned=True)
    rule = book.memory("Do not assume a report was read", pinned=True)
    book.protect()
    book.scene(ok(client.get(book.path + "/chapters/1"))["id"], 2, 9)
    book.who = ["reader", "narrator", "character:Mori"]
    book.review(known)
    book.review(secret, known_from=3)
    book.review(rule)
    answer = ask(client, path, "Mori", anchor=scene)
    assert "arrival" in str(answer) and "SECRET" not in str(answer)
    assert answer["rules"] == ["Do not assume a report was read"]
    assert client.post(path + "/context", json={"query": "Mori", "anchor": scene, "chapter": 3}).status_code == 409
    book.review(known, revoke=True)
    assert "arrival" not in str(ask(client, path, "Mori", anchor=scene))


def test_edition_preview_and_private_route_evidence(client):
    url, root = setup(client)
    ref = unit(client, root, "Panel 2. Rin used Light Line.", "M1")
    claim = submit(client, url, **ref, subject="Light Line", attribute="depicted user", value="Rin")
    approve(client, url, claim)
    release = publish(client, url)
    path = link(client, "A", release)
    other = link(client, "B", release)
    card = ask(client, path, "Light Line")["cards"][0]
    assert card["citations"][0]["preview"] == "Panel 2. Rin used Light Line."
    assert "M1" in card["citations"][0]["locator"]
    base = path.removesuffix("/evidence")
    for text in ("Arrival age 11 or 12. Registration possible, attendance unknown.",
                 "Detour allows registration but misses Reed Step training."):
        chapter = ok(client.post(base + "/chapters", json={"text": text}))
        support = {"chapter": chapter["id"], "revision": chapter["revision"], "quote": text}
        item = create(client, base, text, [support], time=chapter["number"], conclusion="estimated", confidence=70)
        ok(send(client, base, "approve", id=item["id"]))
    age = ask(client, path, "arrival age")["cards"][0]
    assert age["status"] == "estimated" and "11 or 12" in age["citations"][0]["preview"]
    assert "misses Reed Step" in str(ask(client, path, "detour"))
    assert "misses Reed Step" not in str(ask(client, path, "detour", chapter=1))
    assert "misses Reed Step" not in str(ask(client, other, "detour"))


def test_origin_neutral_review_and_offset_guard(client):
    url, root = setup(client)
    rule = submit(client, url, source(client, root, "Guide"), subject="Thread", value="Must touch the lamp.")
    approve(client, url, rule)
    release = publish(client, url)
    text = "Rin used Thread without touching the lamp."
    findings = []
    for origin in ("manual", "import", "mixed", "generated"):
        path = link(client, origin, release)
        saved = anchor(client, path, text)
        chapter = ok(client.get(path.removesuffix("/evidence") + "/chapters/1"))
        authors = {"manual": ["author"], "import": ["import"], "generated": ["agent:scribe"],
                   "mixed": ["agent:scribe", "author"]}
        with Session(engine()) as session:
            for author in authors[origin]:
                session.add(ChapterVersion(chapter_id=chapter["id"], produced_by=author, text=text,
                                           kind="draft" if author.startswith("agent:") else "snapshot"))
            session.commit()
        result = ask(client, path, "Thread", anchor=saved)
        finding = result["findings"][0]
        findings.append((finding["kind"], finding["severity"], finding["reason"], finding["confidence"]))
        wrong = dict(saved, start=1)
        assert client.post(path + "/context", json={"query": "Thread", "anchor": wrong}).status_code == 409
    draft = ask(client, path, "Thread", candidate=text)["findings"][0]
    findings.append((draft["kind"], draft["severity"], draft["reason"], draft["confidence"]))
    assert not draft["confirmation"]
    assert len(set(findings)) == 1
    clean = ask(client, path, "Thread", candidate="Rin touched the burning lamp and completed Thread.")
    assert not clean["findings"]
