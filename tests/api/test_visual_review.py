"""Synthetic images and offline vision stubs. No live provider access."""

import hashlib
import io
import json
import subprocess
from contextlib import contextmanager
from types import SimpleNamespace

import httpx
import pytest
from PIL import Image, ImageDraw
from sqlmodel import Session, select
from test_dispatch_policy import LIMIT, configure
from test_source_isolation import REF, book

from server.db import engine
from server.models import Connection, VisualReview
from server.services import ocr_review, visual_analysis

RIGHT = [500, 0, 1000, 1000]
LEFT = [0, 0, 500, 1000]
BASE = {"revision": 0, "page": 1, "box": RIGHT, "order": 1, "script": "jpn_vert", "rtl": True,
        "threshold": 80, "engine": "manual"}
SILENT = {"text": "", "confidence": 90, "observations": "A thread extends.", "inference": "Motive unknown."}


def example():
    image = Image.new("RGB", (320, 180), "white")
    pen = ImageDraw.Draw(image)
    for x in (10, 170):
        pen.rectangle((x, 10, x + 140, 170), outline="black", width=4)
    return image


def setup(client, project, vision=False):
    out = io.BytesIO()
    example().save(out, format="PNG")
    blob = out.getvalue()
    root = book(project)
    data = dict(REF, family="manga", storage="managed", filename="panel.png",
                digest=hashlib.sha256(blob).hexdigest(), rights=["retain", "extract"] + (["vision"] if vision else []))
    token = client.post(root + "/preview", json=data).json()["confirmation"]
    row = client.post(root + "/register", data={"confirmation": token, "metadata": json.dumps(data)},
                      files={"file": ("panel.png", blob)}).json()
    url = root + "/" + row["id"]
    client.post(url + "/extract", json={}).raise_for_status()
    return url + "/visual"


@pytest.fixture
def workspace(client, project):
    return setup(client, project)


def test_order_and_correction_chain(client, workspace, project):
    page = client.get(workspace + "/1?script=jpn_vert").json()
    assert page["image"] and len(page["panels"]) == 2
    assert page["panels"][0][0] > 450
    assert visual_analysis.panels(example(), False)[0][0] == 0
    assert client.post(workspace, json=dict(BASE, reading=dict(SILENT, speakers="A"))).status_code == 422
    client.post(workspace, json=dict(BASE, reading=SILENT)).raise_for_status()
    second = dict(BASE, revision=1, box=LEFT, order=2, previous=1, reading={
        "text": "Wait!\nRun!", "confidence": 60, "speakers": "1 A, 2 B?", "translation": "Hold! Leave!",
        "continuity": "A deflects the thread."})
    client.post(workspace, json=second).raise_for_status()
    assert client.post(workspace, json=second).status_code == 409
    third = dict(second, revision=2, reading=dict(second["reading"], translation="Stay! Run!"))
    assert client.post(workspace, json=third).json()["items"][-1]["conflict"]
    result = client.post(workspace, json=dict(BASE, revision=3, reading=dict(SILENT, observations="Wire."))).json()
    assert result["items"][2]["stale"] and result["items"][2]["status"] == "recheck"
    assert result["items"][0]["reading"]["text"] == ""
    assert result["items"][1]["uncertain"]
    assert client.get(workspace + "/1").json()["items"][2]["box"] == LEFT
    assert client.get(workspace + "/2").status_code == 404
    other = client.post("/api/projects", json={"title": "Elsewhere"}).json()
    assert client.get(workspace.replace(project["id"], other["id"]) + "/1").status_code == 404
    client.post(workspace.removesuffix("/visual") + "/remove").raise_for_status()
    with Session(engine()) as s:
        assert not s.exec(select(VisualReview)).all()


def test_vertical_retry_and_review(client, workspace, monkeypatch):
    monkeypatch.setattr(ocr_review, "processors", lambda *_: ["tesseract"])
    monkeypatch.setattr(ocr_review, "raster", lambda *args: {"text": "Name", "confidence": 92})
    assert client.post(workspace, json=dict(BASE, engine="rapidocr")).status_code == 403
    item = client.post(workspace, json=dict(BASE, engine="tesseract")).json()["items"][0]
    assert item["status"] == "pending" and item["script"] == "jpn_vert"
    action = {"revision": 1, "ids": [1]}
    result = client.post(workspace + "/review", json=action).json()
    assert result["items"][1]["status"] == "reviewed"
    assert client.post(workspace + "/review", json=action).status_code == 409


def test_vision_cost_consent_and_no_fallback(client, project, monkeypatch):
    url = setup(client, project, True)
    denied = setup(client, project)
    pid = project["id"]
    grant = {"provider": "openai", "operation": "vision", "model": "test-image", "source": True, "fixed": 1500000}
    with Session(engine()) as s:
        s.add(Connection(provider="openai", api_key="fake"))
        s.commit()
    configure(client, pid, [dict(grant, model="fallback"), dict(grant, task="vision")], [LIMIT])
    calls = []

    @contextmanager
    def stream(self, method, endpoint, **kw):
        calls.append(kw["json"])
        yield httpx.Response(200, request=httpx.Request(method, endpoint), json={
            "choices": [{"message": {"content": json.dumps(SILENT)}}]})

    monkeypatch.setattr(httpx.Client, "stream", stream)
    monkeypatch.setattr(ocr_review, "raster", lambda *args: {"image": "synthetic"})
    body = dict(BASE, engine="openai", model="test-image", confirmed=True)
    assert client.post(url, json=dict(body, confirmed=False)).status_code == 422
    assert client.post(url, json=dict(body, model="fallback")).status_code == 403
    assert client.post(denied, json=body).status_code == 403
    assert not calls
    result = client.post(url, json=body)
    assert result.is_success, result.text
    assert result.json()["items"][0]["status"] == "pending"
    assert client.post(url, json=dict(body, revision=1)).status_code == 403
    assert len(calls) == 1
    configure(client, pid, [], revision=1)
    assert client.post(url, json=dict(body, revision=1)).status_code == 403
    assert len(calls) == 1


def test_vertical_language_and_column_order(monkeypatch):
    def run(args, **kwargs):
        assert args[4:8] == ["jpn_vert", "--psm", "5", "tsv"]
        assert kwargs["input"].startswith(b"\x89PNG")
        return subprocess.CompletedProcess(args, 0, stdout=(
            "left\ttop\twidth\theight\tconf\ttext\n"
            "10\t10\t10\t30\t77\t\u4e8c\n"
            "80\t12\t10\t30\t93\t\u4e00\n"
        ).encode())

    monkeypatch.setattr(subprocess, "run", run)
    result = visual_analysis.recognize(example(), "tesseract", "jpn_vert")
    assert result["text"] == "\u4e00\u4e8c" and result["confidence"] == 77
    assert result["lines"][0]["box"] == [80, 12, 90, 42]


def test_vertical_glyph_width_does_not_change_word_order(monkeypatch):
    rows = ("block_num\tpar_num\tline_num\tword_num\tleft\ttop\twidth\theight\tconf\ttext\n"
            "1\t1\t1\t1\t5\t10\t20\t30\t90\tD\n"
            "1\t1\t2\t1\t80\t10\t25\t30\t90\tA\n"
            "1\t1\t2\t2\t65\t40\t55\t30\t90\tB\n"
            "1\t1\t2\t3\t80\t70\t25\t30\t90\tC\n")
    monkeypatch.setattr(subprocess, "run", lambda *a, **kw: SimpleNamespace(stdout=rows.encode()))
    result = visual_analysis.recognize(example(), "tesseract", "jpn_vert")
    assert result["text"] == "ABCD"


def test_pending_and_selective_recheck(client, workspace, project):
    def add(revision, box, text, **options):
        reading = {"text": text, "confidence": options.pop("confidence", 96),
                   "translation": options.pop("translation", ""), "speakers": options.pop("speakers", "")}
        body = dict(BASE, revision=revision, box=box, reading=reading, **options)
        response = client.post(workspace, json=body)
        response.raise_for_status()
        return response.json()["items"]

    cell = [20, 400, 200, 500]
    assert add(0, RIGHT, "Mia", confidence=45)[0]["status"] == "pending"
    assert add(1, LEFT, "Wait", order=2, previous=1, speakers="?", unresolved=True)[1]["status"] == "pending"
    assert add(2, cell, "71 m", order=3)[2]["status"] == "reviewed"
    items = add(3, RIGHT, "Mio")
    assert items[1]["status"] == "recheck" and items[2]["status"] == "reviewed"
    items = add(4, LEFT, "Wait", order=2, previous=4, speakers="Ren", translation="Stay")
    assert items[-1]["status"] == "reviewed"
    items = add(5, LEFT, "Wait", order=2, previous=4, speakers="Ren", translation="Hold")
    assert items[-1]["unresolved"] and items[-1]["status"] == "pending"
    items = add(6, cell, "17 m", order=3)
    assert items[-1]["status"] == "reviewed" and items[5]["status"] == "pending"
    items = add(7, LEFT, "Wait", order=2, previous=4, speakers="Ren", translation="Hold")
    assert items[-1]["status"] == "reviewed"
    receipt = workspace.split("/")[-2]
    url = book(project) + "/language"
    units = client.get(url + "/units/" + receipt).json()
    assert {u["text"] for u in units} == {"Mio", "Wait", "17 m"}
    match = next(u for u in units if u["text"] == "17 m")
    assert match["box"] == cell and match["page"] == 1
    origin = {"receipt": receipt, "unit": match["unit"]}
    response = client.post(url + "/compare", json={"revision": 0, "source": "ja", "target": "en",
                                                   "origin": origin, "alternative": "17 meters"})
    response.raise_for_status()
    saved = client.get(url + "/history").json()[0]["origin"]
    history = client.get(workspace + "/" + str(saved["page"])).json()["items"]
    assert [i["reading"]["text"] for i in history if i["box"] == saved["box"]] == ["71 m", "17 m"]
    assert history[0]["reading"]["text"] == "Mia" and history[1]["reading"]["speakers"] == "?"
