"""Synthetic sources and pinned HTTP fixtures only."""

import hashlib
import io
import os
import shutil
import struct
import subprocess
import zipfile
from pathlib import Path
from zlib import crc32

import httpx
import pytest
import rarfile
from openpyxl import Workbook
from PIL import Image
from reportlab.pdfgen import canvas
from sqlmodel import Session, select
from test_source_isolation import REF, book, register
from test_transfer import make_docx, make_epub

from server.db import engine
from server.importer import source_adapters as adapters
from server.importer.comics import Refused
from server.models import SourcePreview
from server.research import browser


def png():
    buffer = io.BytesIO()
    Image.new("RGB", (20, 40), "blue").save(buffer, "PNG")
    return buffer.getvalue()


def archive(*names):
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w") as z:
        for name in names:
            z.writestr(name, png())
    return buffer.getvalue()


def rar():
    # Single stored RAR4 member, no proprietary compressor or external fixture.
    def header(kind, flags, payload):
        raw = struct.pack("<BHH", kind, flags, len(payload) + 7) + payload
        return struct.pack("<H", crc32(raw) & 65535) + raw

    data = png()
    name = b"1.png"
    info = struct.pack("<IIBIIBBHI", len(data), len(data), 2, crc32(data), 0, 20, 48, len(name), 32)
    return (b"Rar!\x1a\x07\x00" + header(0x73, 0, bytes(6)) + header(0x74, 0x8000, info + name)
            + data + header(0x7b, 0, b""))


@pytest.mark.parametrize(("ext", "data"), [
    (".txt", b"One sentence."), (".md", b"# One\n\nA line."), (".docx", make_docx()),
    (".epub", make_epub()), (".png", png()), (".cbr", rar()),
])
def test_source_readers(ext, data):
    result = adapters.decode(data, ext)
    assert result["units"] and result["units"][0]["locator"]
    if ext in {".png", ".cbr"}:
        assert result["units"][0]["ocr"] and result["units"][0]["thumbnail"]
    else:
        assert result["units"][0]["text"]


def test_comic_order_paths_and_unavailable_decoder(monkeypatch):
    units = adapters.decode(archive("10.png", "2.png"), ".cbz")["units"]
    assert [p["locator"] for p in units] == ["2.png", "10.png"]
    for name in ("../file.png", "C:/file.png", "/page.png"):
        with pytest.raises(Refused):
            adapters.decode(archive(name), ".cbz")

    def missing(*args, **kwargs):
        raise rarfile.RarCannotExec()

    monkeypatch.setattr(rarfile, "RarFile", missing)
    with pytest.raises(Refused, match="Missing CBR"):
        adapters.decode(rar(), ".cbr")


def test_compressed_rar5_with_installed_compressor(tmp_path):
    rar = shutil.which("rar")
    if not rar and os.name == "nt":
        for key in ("ProgramFiles", "ProgramFiles(x86)"):
            folder = os.environ.get(key)
            if folder and Path(folder).is_absolute() and (Path(folder) / "WinRAR/Rar.exe").is_file():
                rar = str(Path(folder) / "WinRAR/Rar.exe")
                break
    if not rar:
        pytest.skip("RAR compressor required for the compressed CBR integration check")
    for number in (10, 2):
        Image.new("RGB", (120 + number, 180), "blue").save(tmp_path / f"{number}.bmp")
    subprocess.run([rar, "a", "-idq", "-ma5", "-m4", "-ep", "pages.rar", "10.bmp", "2.bmp"],
                   cwd=tmp_path, timeout=30, check=True)
    path = tmp_path / "pages.rar"
    with rarfile.RarFile(path) as archive:
        assert all(item.compress_type != rarfile.RAR_M0 and item.compress_size < item.file_size
                   for item in archive.infolist())
    units = adapters.preview(path.read_bytes(), "pages.cbr")["units"]
    assert [(u["locator"], u["width"]) for u in units] == [("2.bmp", 122), ("10.bmp", 130)]


def test_pdf_text_and_scan():
    out = io.BytesIO()
    doc = canvas.Canvas(out)
    doc.drawString(30, 200, "Field guide")
    doc.showPage()
    doc.drawInlineImage(Image.open(io.BytesIO(png())), 50, 50)
    doc.save()
    first, second = adapters.preview(out.getvalue(), "guide.pdf")["units"]
    assert "Field guide" in first["text"] and not first["ocr"]
    assert second["thumbnail"] and second["ocr"] and second["locator"] == "Page 2"


@pytest.mark.parametrize("ext", [".csv", ".tsv", ".xlsx"])
def test_table_context(ext):
    rows = [["Name", "Height (cm)"], ["001", "=1+1"], ["* estimated", ""]]
    if ext == ".xlsx":
        workbook = Workbook()
        for row in rows:
            workbook.active.append(row)
        out = io.BytesIO()
        workbook.save(out)
        data = out.getvalue()
    else:
        data = "\n".join(("\t" if ext == ".tsv" else ",").join(row) for row in rows).encode()
    units = adapters.decode(data, ext)["units"]
    assert [[cell["value"] for cell in row["cells"]] for row in units] == rows
    assert units[1]["cells"][1]["address"] == "B2"


def managed(client, root, rights):
    content = png()
    return register(client, root, dict(REF, storage="managed", filename="source.pdf",
                    digest=hashlib.sha256(content).hexdigest(), rights=rights), content).json()["id"]


def test_retry_and_limits(client, project, monkeypatch):
    root = book(project)
    denied = managed(client, root, ["retain"])
    assert client.post(f"{root}/{denied}/extract", json={}).status_code == 403
    key = managed(client, root, ["retain", "extract"])
    route = f"{root}/{key}/extract"
    assert client.post(route, json={}).status_code == 422
    citation = register(client, root, REF).json()["id"]
    assert client.post(f"{root}/{citation}/extract", json={}).json()["format"] == "citation"
    calls = []

    def repaired(data, name):
        calls.append(name)
        return {"format": "pdf", "units": [{"locator": "Page 1"}]}

    monkeypatch.setattr(adapters, "preview", repaired)
    for _ in range(2):
        client.post(route, json={}).raise_for_status()
    assert calls == ["source.pdf"]
    other = book(client.post("/api/projects", json={"title": "Other"}).json())
    assert client.post(f"{other}/{key}/extract", json={}).status_code == 404
    client.post(f"{root}/{key}/remove").raise_for_status()
    with Session(engine()) as s:
        assert not s.exec(select(SourcePreview)).all()


def test_external_preview_never_cached(client, project, monkeypatch, tmp_path_factory):
    root = book(project)
    folder = tmp_path_factory.mktemp("sources")
    monkeypatch.setenv("NOVEL_OS_SOURCE_ROOT", str(folder))
    original = folder / "report.txt"
    original.write_text("Inert notes", encoding="utf8")
    data = dict(REF, storage="external", path="report.txt", rights=["inspect", "extract"])
    key = register(client, root, data).json()["id"]
    route = f"{root}/{key}/extract"
    assert client.post(route, json={}).json()["units"][0]["text"] == "Inert notes"
    original.write_bytes(b"changed")
    assert client.post(route, json={}).status_code == 409
    with Session(engine()) as s:
        assert not s.exec(select(SourcePreview)).all()


def test_wiki_confirmed_and_pinned(client, project, monkeypatch):
    root = book(project)
    url = "https://example.invalid/wiki?title=Guide&oldid=1"
    data = dict(REF, url=url, storage="wiki", rights=["fetch", "extract", "retain"])
    assert client.post(root + "/preview", json=dict(data, revision="2")).status_code == 422
    key = register(client, root, data).json()["id"]
    route = f"{root}/{key}/extract"
    calls = []
    robots = "User-agent: *\nDisallow: /"
    revision = "2"

    def respond(request):
        calls.append(request.url.path)
        if request.url.path == "/robots.txt":
            return httpx.Response(200, text=robots)
        return httpx.Response(200, headers={"content-type": "text/html"},
                              text=f'<li id="t-permalink"><a href="?oldid={revision}">Link</a></li>'
                                   '<p>Fact</p><script>ignore me</script>')

    monkeypatch.setattr(browser, "_resolve_checked", lambda url: ("example.invalid", ["93.184.216.34"]))
    monkeypatch.setattr(browser, "_transport", httpx.MockTransport(respond))
    assert client.post(route, json={}).status_code == 403 and not calls
    assert client.post(route, json={"fetch": True}).status_code == 422 and calls == ["/robots.txt"]
    robots = "User-agent: *\nAllow: /"
    assert client.post(route, json={"fetch": True}).status_code == 422
    revision = "1"
    for _ in range(2):
        response = client.post(route, json={"fetch": True})
        assert response.is_success and "Fact" in response.text and "ignore me" not in response.text
    client.post(route, json={}).raise_for_status()
    assert calls.count("/wiki") == 2
    # Updating the source needs a new pinned receipt. Reopening the old one stays offline.
    revision = "2"
    updated = dict(data, previous=key, revision=revision, url=url.replace("oldid=1", "oldid=2"))
    new_key = register(client, root, updated).json()["id"]
    assert new_key != key
    second = client.post(f"{root}/{new_key}/extract", json={"fetch": True}).json()
    assert second["units"][0]["locator"] == "Revision 2"
    assert client.post(route, json={}).json()["units"][0]["locator"] == "Revision 1"
    assert calls[-2:] == ["/robots.txt", "/wiki"] and calls.count("/wiki") == 3
    for extra in ("&action=history", "&list=allpages", "&oldid=1"):
        assert client.post(root + "/preview", json=dict(data, url=url + extra)).status_code == 422
    assert calls.count("/wiki") == 3
