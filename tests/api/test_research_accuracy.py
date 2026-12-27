"""Synthetic source attribution, uncertainty and timed access without generation."""

from test_audience_scope import Book
from test_finding_scope import ask
from test_release_policy import apply, approve, link, ok, publish, setup, source, submit


def test_claim_scope_and_superseded_citations(client):
    url, root = setup(client)
    first = submit(client, url, source(client, root, "Field Guide"), subject="Brook", attribute="route",
                   value="cavern", aliases=["River"])
    approve(client, url, first)
    a = link(client, "Original", publish(client, url))
    revised = submit(client, url, source(client, root, "Correction"), subject="Brook", attribute="route",
                     value="valley", replaces=first["id"], basis="retcon")
    approve(client, url, revised)
    b = link(client, "Variant", publish(client, url))
    apply(client, b, "override", fact=first["fact"], value="detour")

    for path in (a, b, a):
        result = ask(client, path, "Brook route")
        card = result["cards"][0]
        assert card["status"] == "verified"
        chosen, = [c for c in card["citations"] if c["selected"]]
        assert chosen["id"] == (first if path == a else revised)["id"]
        assert not chosen["superseded"]
        assert chosen["value"] == card["value"]
        assert "First r1" in chosen["locator"] and "p. 9" in chosen["locator"]
        assert ("detour" in str(result)) == (path == b)
        if path == b:
            previous, = [c for c in card["citations"] if c["superseded"]]
            assert previous["id"] == first["id"] and not previous["selected"]
        for question in ("Brook height", "Brook route in winter", "Brook route 1820"):
            result = ask(client, path, question)
            assert result["cards"][0]["status"] == "related evidence"
            assert "No verified canon answer" in str(result["gaps"])
    assert ask(client, b, "cavern")["cards"][0]["status"] == "related evidence"
    assert ask(client, a, "River")["cards"][0]["status"] == "verified"
    assert not ask(client, a, "valley")["cards"]


def test_earlier_view_after_later_reveal(client, project):
    book = Book(client, project)
    path = book.path + "/evidence"
    chapters = [ok(client.post(book.path + "/chapters", json={"text": text}))
                for text in ("Later scene", "Flashback")]
    shared = book.memory("Signal expected")
    secret = book.memory("Signal means two bells")
    book.protect()
    for chapter, time in zip(chapters, (4, 2), strict=True):
        book.scene(chapter["id"], time, chapter["number"] + 4)
    book.who = ["reader", "narrator", "character:Mori"]
    book.review(shared)
    book.review(secret, known_from=3, reveal_at=3)
    for number in (2, 1, 2):
        result = ask(client, path, "Signal", chapter=number)
        assert "Signal expected" in str(result)
        assert ("two bells" in str(result)) == (number == 1)
        assert all(c["view"] == "Story" for c in result["cards"])
