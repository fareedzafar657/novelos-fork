"""Synthetic, offline Source inbox acceptance checks. No user documents or websites."""

import hashlib
import io
import json

from openpyxl import Workbook
from PIL import Image, ImageDraw
from reportlab.pdfgen import canvas
from sqlmodel import Session, select
from test_release_policy import approve, publish, setup, submit
from test_source_formats import archive, png
from test_source_isolation import REF, book, register, review
from test_transfer import make_docx, make_epub
from test_universe_membership import change

from server.db import engine
from server.importer import source_adapters
from server.importer.comics import Refused
from server.models import Chapter, SourcePreview


def pdf(scan):
    out = io.BytesIO()
    doc = canvas.Canvas(out, invariant=1)
    for page in (1, 2):
        if scan:
            sheet = Image.new("RGB", (480, 220), "white")
            ImageDraw.Draw(sheet).text((30, 60), f"River survey {page}", fill="black", font_size=36)
            doc.drawInlineImage(sheet, 50, 400)
        else:
            doc.drawString(30, 200, f"Entry {page}")
        doc.showPage()
    doc.save()
    return out.getvalue()


def samples():
    rows = [["Name", "Span (m)"], ["North", "17*"], ["* At low tide", ""]]
    workbook = Workbook()
    for row in rows:
        workbook.active.append(row)
    out = io.BytesIO()
    workbook.save(out)
    return {
        "notes.txt": b"River survey.",
        "guide.md": b"# First\n\nNorth gate.\n\n# Second\n\nSouth gate.",
        "book.docx": make_docx(),
        "reading.epub": make_epub(),
        "text.pdf": pdf(False),
        "scan.pdf": pdf(True),
        "page.png": png(),
        "comic.cbz": archive("10.png", "2.png"),
        "data.csv": b"Name,Span (m)\nNorth,17*\n* At low tide,",
        "data.tsv": b"Name\tSpan (m)\nNorth\t17*\n* At low tide\t",
        "data.xlsx": out.getvalue(),
    }


def upload(client, root, name, content, **changes):
    meta = dict(REF, title=name, family="other", storage="managed", filename=name,
                digest=hashlib.sha256(content).hexdigest(), rights=["retain", "extract"], locator=name)
    meta.update(changes)
    fields = {"metadata": json.dumps(meta), "confirmation": review(client, root, meta)["confirmation"]}
    response = client.post(root + "/register", data=fields, files={"file": (name, content)})
    response.raise_for_status()
    row = response.json()
    assert all(row[k] == meta[k] for k in ("destination", "family", "edition", "revision", "rights", "locator"))
    return row


def read(client, root, row):
    result = client.post(f"{root}/{row['id']}/extract", json={})
    result.raise_for_status()
    return result.json()


def test_format_matrix_reopens_ordered_units(client, project):
    root = book(project)
    for extra in ({}, {"url": "https://example.invalid/entry"}):
        row = register(client, root, dict(REF, **extra)).json()
        assert read(client, root, row) == {"format": "citation", "units": [
            {"locator": REF["locator"], "title": REF["title"]}]}
    for name, data in samples().items():
        row = upload(client, root, name, data)
        result = read(client, root, row)
        units = result["units"]
        assert units and all(u["locator"] for u in units)
        assert read(client, root, row) == result
        locators = [u["locator"] for u in units]
        if name.startswith("data."):
            assert [u["cells"][1]["address"] for u in units] == ["B1", "B2", "B3"]
            assert [[c["value"] for c in u["cells"]] for u in units] == [
                ["Name", "Span (m)"], ["North", "17*"], ["* At low tide", ""]]
        elif name.endswith(".pdf"):
            assert locators == ["Page 1", "Page 2"]
            assert all(u["thumbnail"] and u["ocr"] == (name == "scan.pdf") for u in units)
            if name == "scan.pdf":
                assert all(not u["text"] for u in units)
                assert units[0]["thumbnail"] != units[1]["thumbnail"]
            if name == "text.pdf":
                assert [u["text"] for u in units] == ["Entry 1", "Entry 2"]
        elif name.endswith(".cbz"):
            assert locators == ["2.png", "10.png"]
        elif name.endswith(".png"):
            assert locators == ["Image 1"] and units[0]["ocr"] and units[0]["thumbnail"]
        else:
            markers = {"notes.txt": ["River survey"], "guide.md": ["North gate", "South gate"],
                       "book.docx": ["Iris crossed", "trees were glass", "Winter came"],
                       "reading.epub": ["She walked", "The sea & the sky"]}[name]
            titles = {"guide.md": ["First", "Second"], "book.docx": ["The Bridge", "The Orchard", "Chapter 3"],
                      "reading.epub": ["The Salt Road", "Harbour"]}
            if name in titles:
                assert [u["title"] for u in units] == titles[name]
            assert locators == [f"Chapter {i + 1}" for i in range(len(markers))]
            assert all(marker in unit["text"] for marker, unit in zip(markers, units, strict=True))


def test_batch_resume_and_reregister_preserve_grants_and_editions(client, project, monkeypatch):
    root = book(project)
    first = upload(client, root, "notes.txt", b"Old text")
    damaged = upload(client, root, "bad.pdf", b"Not a PDF")
    last = upload(client, root, "last.md", b"# End\n\nFinished.")
    calls = []
    decode = source_adapters.preview

    def interrupted(data, name):
        calls.append(name)
        if name == "last.md" and calls.count(name) == 1:
            raise Refused("Interrupted")
        return decode(data, name)

    monkeypatch.setattr(source_adapters, "preview", interrupted)
    original = read(client, root, first)
    for row in (damaged, last):
        assert client.post(f"{root}/{row['id']}/extract", json={}).status_code == 422
    ready = {row["id"]: row["ready"] for row in client.get(root).json()}
    assert ready == {first["id"]: True, damaged["id"]: False, last["id"]: False}
    assert read(client, root, last)["units"][0]["text"] == "Finished."
    assert upload(client, root, "notes.txt", b"Old text")["id"] == first["id"]
    assert read(client, root, first) == original
    assert calls == ["notes.txt", "bad.pdf", "last.md", "last.md"]
    revised = upload(client, root, "notes.txt", b"New text", edition="Second", revision="2", previous=first["id"])
    assert read(client, root, revised)["units"][0]["text"] == "New text"
    assert read(client, root, first) == original
    restricted = upload(client, root, "notes.txt", b"Old text", rights=["retain"])
    assert restricted["id"] != first["id"]
    assert client.post(f"{root}/{restricted['id']}/extract", json={}).status_code == 403
    assert len(client.get(root).json()) == 5
    client.post(f"{root}/{first['id']}/remove").raise_for_status()
    assert client.post(f"{root}/{first['id']}/extract", json={}).status_code == 404
    with Session(engine()) as s:
        assert not s.get(SourcePreview, first["id"])
        assert not s.exec(select(Chapter)).all()


def test_new_edition_does_not_replace_a_released_citation(client, project):
    library, root = setup(client)
    metadata = {"family": "guide", "destination": "candidate"}
    first = upload(client, root, "guide.txt", b"East Arch", **metadata)
    claim = submit(client, library, first["id"], value="East Arch")
    approve(client, library, claim)
    change(client, project, publish(client, library))
    second = upload(client, root, "guide.txt", b"West Arch", **metadata,
                    edition="Second", revision="2", previous=first["id"])
    assert second["previous"] == first["id"]
    assert read(client, root, second)["units"][0]["text"] == "West Arch"
    assert read(client, root, first)["units"][0]["text"] == "East Arch"

    def hits():
        response = client.post(f"/api/projects/{project['id']}/retrieval/search",
                               json={"query": "Arch", "kind": "library", "mode": "lexical"})
        response.raise_for_status()
        return response.json()["hits"]

    result, = hits()
    assert result["id"] == claim["fact"] and "East Arch" in result["text"]
    assert "First" in result["locator"]
    client.post(f"{root}/{first['id']}/remove").raise_for_status()
    assert hits() == []
    assert read(client, root, second)["units"][0]["text"] == "West Arch"
