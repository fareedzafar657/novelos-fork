"""Versioned universe structures using synthetic release data and a stubbed model."""

import copy
import json

import pytest
from sqlmodel import Session

from server import llm
from server.db import engine
from server.models import Agent
from server.models.universe_schema import Proposal
from server.services.schema_changes import preview

LIB = "/api/universes"
BASE = {"format_version": 1, "name": "Islands"}
FIELDS = [
    {"key": "a", "name": "Capacity", "kind": "number", "minimum": 0},
    {"key": "b", "name": "Used", "kind": "number"},
    {"key": "left", "name": "Remaining", "kind": "number", "formula": {"left": "a", "op": "-", "right": "b"}},
    {"key": "live", "name": "Active", "kind": "boolean"},
    {"key": "date", "name": "Start", "kind": "text", "required": True, "when": {"field": "live", "equals": True}},
    {"key": "home", "name": "Home", "kind": "reference", "target": "place"},
]
DRAFT = {"structure": {"categories": [
    {"key": "place", "name": "Place"},
    {"key": "unit", "name": "Unit", "fields": FIELDS},
    {"key": "crew", "name": "Crew", "parent": "unit"},
]}, "records": [
    {"key": "island", "name": "Private island", "category": "place"},
    {"key": "one", "name": "First", "category": "crew", "values": {"a": 8, "b": 3, "live": True, "home": "island"},
     "evidence": {"a": "Logbook p. 4"}},
    {"key": "two", "name": "Second", "category": "crew", "values": {"a": 5, "live": False}},
]}


def url(row):
    return LIB + "/releases/" + row["id"] + "/structure"


def publish(client, row, body):
    check = client.post(url(row) + "/preview", json=body)
    assert check.is_success, check.text
    report = check.json()
    response = client.post(url(row) + "/publish", json={**body, "confirmation": report["confirmation"]})
    assert response.status_code == 201, response.text
    return response.json(), report


def pin(client, book, release):
    path = "/api/projects/" + book["id"] + "/universe"
    choice = {"release_id": release["id"]}
    token = client.post(path + "/preview", json=choice).json()["confirmation"]
    client.put(path, json={**choice, "confirmation": token}).raise_for_status()


def test_split_map_and_rollback_keep_prior_meaning(client, project):
    first = client.post(LIB, json=BASE).json()
    base, initial = publish(client, first, {"draft": DRAFT})
    assert initial["results"][1]["active"]["left"] == 5
    assert initial["results"][1]["pending"] == ["date"]
    assert "date" in initial["results"][2]["inactive"]
    pin(client, project, base)
    change = copy.deepcopy(DRAFT)
    categories = change["structure"]["categories"]
    categories.append({"key": "fleet", "name": "Fleet", "parent": "unit"})
    change["records"][1]["category"] = "fleet"
    fields = categories[1]["fields"]
    fields[1]["name"] = "Spent"
    fields.append({"key": "limit", "name": "Capacity", "kind": "number", "required": True})
    report = client.post(url(base) + "/preview", json={"draft": change}).json()
    assert report["pins"][0]["number"] == 2
    assert report["affected"] == ["one", "two"]
    choice, = report["suggestions"]
    assert choice["evidence"] == "Logbook p. 4"
    assert choice["value"] == 8
    change["mappings"] = [choice["mapping"]]
    assert client.post(url(base) + "/publish", json={
        "draft": change, "confirmation": report["confirmation"]}).status_code == 409
    new, approved = publish(client, base, {"draft": change})
    assert approved["records"][1]["values"]["limit"] == 8
    assert "limit" in approved["results"][2]["pending"]
    assert client.get(url(base)).json()["draft"]["records"][1]["category"] == "crew"
    assert client.get("/api/projects/" + project["id"]).json()["universe"]["release_id"] == base["id"]
    assert client.post(url(base) + "/preview", json={"draft": change}).status_code == 409
    restored, rollback = publish(client, new, {"rollback_to": base["id"]})
    assert restored["number"] == 4
    assert rollback["removed"][0]["field"] == "limit"
    assert client.get(url(restored)).json() == client.get(url(base)).json()
    assert client.get(url(new)).json()["draft"]["records"][1]["category"] == "fleet"


@pytest.mark.parametrize("bad", ["cycle", "condition", "inheritance", "target", "link", "wrong_type",
                                 "duplicate", "bounds", "formula_input", "missing", "division"])
def test_invalid_structure_or_record(bad):
    draft = copy.deepcopy(DRAFT)
    types = draft["structure"]["categories"]
    fields = types[1]["fields"]
    values = draft["records"][1]["values"]
    match bad:
        case "cycle":
            fields[0]["formula"] = {"left": "left", "op": "+", "right": "b"}
        case "condition":
            fields[3]["when"] = {"field": "date", "equals": "soon"}
        case "inheritance":
            types[1]["parent"] = "crew"
        case "target":
            fields[5]["target"] = "unknown"
        case "link":
            values["home"] = "one"
        case "wrong_type":
            values["a"] = True
        case "duplicate":
            types[2]["fields"] = [fields[0]]
        case "bounds":
            values["a"] = -1
        case "formula_input":
            values["left"] = 9
        case "missing":
            fields[2]["formula"]["right"] = "missing"
        case "division":
            fields[2]["formula"]["op"] = "/"
            values["b"] = 0
    prior = Proposal.model_validate(DRAFT)
    with pytest.raises(ValueError):
        preview(prior.structure, prior.records, Proposal.model_validate(draft))


def test_import_revision_guard_and_pin_change(client, project):
    base = client.post(LIB, json=BASE).json()
    other = client.post(LIB, json=BASE).json()
    assert client.post(url(base) + "/preview", json={"rollback_to": other["id"]}).status_code == 409
    config = {**BASE, "structure": DRAFT["structure"]}
    route = LIB + "/" + base["universe_id"] + "/releases"
    assert client.post(route, json={"base_release_id": base["id"], "config": config}).status_code == 409
    response = client.post(url(base) + "/preview", json={"draft": DRAFT}).json()
    pin(client, project, base)
    assert client.post(url(base) + "/publish", json={
        "draft": DRAFT, "confirmation": response["confirmation"]}).status_code == 409
    release, _ = publish(client, base, {"draft": DRAFT})
    assert "Private island" not in json.dumps(release["config"])
    template = client.post(LIB, json=release["config"]).json()
    assert not client.get(url(template)).json()["draft"]["records"]
    revision = client.post(route, json={"base_release_id": release["id"], "config": release["config"]}).json()
    assert client.get(url(revision)).json() == client.get(url(release)).json()


def test_suggestions_only_send_definitions_and_require_pin(client, project, monkeypatch):
    base, _ = publish(client, client.post(LIB, json=BASE).json(), {"draft": DRAFT})
    with Session(engine()) as s:
        agent = Agent(project_id=project["id"], name="Mapper", role="custom")
        aid = agent.id
        s.add(agent)
        s.commit()
    shape = copy.deepcopy(DRAFT["structure"])
    shape["categories"][1]["fields"].append({"key": "amount", "name": "Amount", "kind": "number"})
    body = {"structure": shape, "agent_id": aid, "project_id": project["id"]}
    calls = []

    def answer(session, system, user, **kw):
        calls.append(user)
        assert kw["agent"].id == aid
        return '{"pairs":[{"source":"a","target":"amount"},{"source":"a","target":"missing"}]}', None, ""

    monkeypatch.setattr(llm, "complete", answer)
    path = url(base) + "/suggest"
    assert client.post(path, json=body).status_code == 409
    pin(client, project, base)
    assert len(client.post(path, json=body).json()) == 2
    assert "Private island" not in calls[0] and "Logbook" not in calls[0]
    client.post("/api/projects/" + project["id"] + "/access/protect").raise_for_status()
    assert client.post(path, json=body).status_code == 403
    assert len(calls) == 1


def test_workspace_backup_keeps_values_out_of_portable_formats(client, project, tmp_path_factory, monkeypatch):
    import io
    import sqlite3
    import zipfile
    from contextlib import closing

    from cryptography.fernet import Fernet

    folder = tmp_path_factory.mktemp("structures")
    (folder / ".novelos-target").touch()
    monkeypatch.setenv("NOVEL_OS_BACKUP_DIR", str(folder))
    key = Fernet.generate_key()
    monkeypatch.setenv("NOVEL_OS_BACKUP_KEY", key.decode())
    release, _ = publish(client, client.post(LIB, json=BASE).json(), {"draft": DRAFT})
    pin(client, project, release)
    portable = client.get("/api/projects/" + project["id"] + "/backup")
    with zipfile.ZipFile(io.BytesIO(portable.content)) as book:
        assert b"Logbook" not in book.read("book.json")
    result = client.post("/api/setup/backup")
    assert result.is_success, result.text
    data = (folder / result.json()["archive"]).read_bytes()
    path = folder / "review.db"
    with zipfile.ZipFile(io.BytesIO(Fernet(key).decrypt(data))) as archive:
        path.write_bytes(archive.read("novel_os.db"))
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as db:
        records = db.execute("SELECT records FROM universesnapshot WHERE release_id = ?", (release["id"],)).fetchone()
    assert json.loads(records[0])[1]["evidence"]["a"] == "Logbook p. 4"
