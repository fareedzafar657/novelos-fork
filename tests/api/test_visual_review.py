"""Synthetic images and offline vision stubs. No live provider access."""

import hashlib
import io
import json
import subprocess
from contextlib import contextmanager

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
