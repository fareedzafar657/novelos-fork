"""Release-scoped rule authoring, using synthetic records and no provider traffic."""

import json

import pytest
from sqlmodel import Session

from server import llm
from server.db import engine
from server.models import Agent

LIB = "/api/universes"
SHAPE = {"categories": [{"key": "device", "name": "Device", "fields": [
    {"key": "active", "name": "Running", "kind": "boolean"},
    {"key": "power", "name": "Charge", "kind": "number"},
    {"key": "override", "name": "Bypass", "kind": "boolean"},
]}, {"key": "lamp", "name": "Lamp", "parent": "device"}]}
CHARGE = {"field": "power", "op": "gt", "value": 0}
RULE = {"key": "power", "title": "Power required", "kind": "strict", "severity": "error",
        "category": "device", "when": [{"field": "active", "op": "eq", "value": True}],
        "alternatives": [CHARGE], "action": "require",
        "exceptions": [{"field": "override", "op": "eq", "value": True, "reason": "Emergency bypass"}]}


def row(key, **values):
    return {"key": key, "name": "Sensitive " + key, "category": "lamp", "values": values}


def path(release):
    return LIB + "/releases/" + release["id"]


def approved(client, url, body):
    result = client.post(url + "/preview", json=body)
    assert result.is_success, result.text
    preview = result.json()
    response = client.post(url + "/publish", json={**body, "confirmation": preview["confirmation"]})
    assert response.is_success, response.text
    return response.json(), preview


@pytest.fixture
def base(client):
    first = client.post(LIB, json={"format_version": 1, "name": "Harbor", "structure": SHAPE}).json()
    records = [row("normal", active=True, power=2, override=False),
               row("empty", active=True, power=0, override=False),
               row("allowed", active=True, power=0, override=True),
               row("unknown", active=True, override=False),
               row("uncertain", active=True, power=0),
               row("idle", active=False)]
    return approved(client, path(first) + "/structure", {"draft": {"structure": SHAPE, "records": records}})[0]


def pin(client, project, release):
    url = "/api/projects/" + project["id"] + "/universe"
    body = {"release_id": release["id"]}
    token = client.post(url + "/preview", json=body).json()["confirmation"]
    client.put(url, json={**body, "confirmation": token}).raise_for_status()


def test_decisions_and_immutable_project_pin(client, project, base):
    scenario = row("trial", active=True, power=-1, override=False)
    extra = {**RULE, "key": "optional", "kind": "tendency",
             "alternatives": [CHARGE, {"field": "power", "op": "eq", "value": -1}]}
    rules = [RULE, extra, {**RULE, "key": "idea", "kind": "speculation"}]
    release, report = approved(client, path(base) + "/rules", {"rules": rules, "scenario": scenario})
    results = {(d["rule"], d["record"]): d for d in report["decisions"]}
    assert results["power", "normal"]["status"] == "pass"
    assert results["power", "empty"]["severity"] == "error"
    assert results["power", "allowed"]["reason"] == "Emergency bypass"
    assert results["power", "unknown"]["missing"] == ["Charge"]
    assert results["power", "uncertain"]["status"] == "unresolved"
    assert results["power", "idle"]["status"] == "outside"
    assert results["power", "trial"]["status"] == "violation"
    assert results["optional", "trial"]["status"] == "pass"
    assert results["optional", "empty"]["severity"] == "warning"
    assert results["idea", "empty"]["status"] == "hypothesis"
    assert results["idea", "empty"]["severity"] == "info"
    check = "/api/projects/" + project["id"] + "/continuity/rules"
    assert client.post(check, json={}).status_code == 404
    pin(client, project, release)
    newer, _ = approved(client, path(release) + "/rules", {"rules": []})
    review = client.post(check, json={"scenario": scenario})
    assert review.headers["cache-control"] == "no-store"
    assert review.json()["decisions"] == report["decisions"]
    assert client.post(check, json={"release_id": newer["id"]}).status_code == 422
    assert "Sensitive trial" not in client.post(check, json={}).text
    assert client.post(path(newer) + "/rules/review", json={}).json()["rules"] == []
    assert client.post(path(release) + "/rules/preview", json={"rules": []}).status_code == 409


def test_contradiction_and_stale_approval(client, base):
    url = path(base) + "/rules"
    for other in [{**RULE, "action": "forbid"}, {**RULE, "alternatives": [{**CHARGE, "op": "le"}]}]:
        body = {"rules": [RULE, {**other, "key": "opposite"}]}
        preview = client.post(url + "/preview", json=body).json()
        assert preview["conflicts"][0]["blocking"]
        assert client.post(url + "/publish", json={**body, "confirmation": preview["confirmation"]}).status_code == 409
        assert client.post(url + "/publish", json={"rules": [RULE], "confirmation": preview["confirmation"]}).status_code == 409
    soft = {**RULE, "key": "opposite", "action": "forbid", "kind": "speculation"}
    _, report = approved(client, url, {"rules": [RULE, soft]})
    assert not report["conflicts"][0]["blocking"]


def test_bounded_language_and_schema_compatibility(client, base):
    url = path(base) + "/rules"
    for test in ({**CHARGE, "op": "eval"}, {**CHARGE, "field": "missing"}, {**CHARGE, "value": "1 + 2"},
                 {**CHARGE, "field": "active", "value": True}):
        assert client.post(url + "/preview", json={"rules": [{**RULE, "alternatives": [test]}]}).status_code == 422
    assert client.post(url + "/preview", json={"rules": [RULE] * 65}).status_code == 422
    assert client.post(url + "/preview", json={"rules": [RULE, RULE]}).status_code == 422
    release, _ = approved(client, url, {"rules": [RULE]})
    data = client.get(path(release) + "/structure").json()["draft"]
    next_release, _ = approved(client, path(release) + "/structure", {"draft": data})
    assert client.post(path(next_release) + "/rules/review", json={}).json()["rules"][0]["key"] == "power"
    data["structure"]["categories"][0]["fields"].pop(1)
    result = client.post(path(next_release) + "/structure/preview", json={"draft": data})
    assert result.status_code == 422 and "missing field" in result.text
    assert "Power required" not in json.dumps(next_release["config"])


def test_proposal_is_not_activation(client, project, base, monkeypatch):
    with Session(engine()) as s:
        agent = Agent(project_id=project["id"], name="Writer", role="custom")
        aid = agent.id
        s.add(agent)
        s.commit()
    calls = []

    def respond(session, system, user, **kw):
        calls.append(user)
        assert kw["agent"].id == aid
        return json.dumps(RULE), None, ""

    monkeypatch.setattr(llm, "complete", respond)
    body = {"description": "Running devices need power", "project_id": project["id"], "agent_id": aid}
    url = path(base) + "/rules"
    assert client.post(url + "/suggest", json=body).status_code == 409
    pin(client, project, base)
    proposal = client.post(url + "/suggest", json=body).json()
    assert proposal["description"] == body["description"] and proposal["key"] != RULE["key"]
    assert "Sensitive" not in calls[0]
    assert client.post(url + "/review", json={}).json()["rules"] == []
    client.post("/api/projects/" + project["id"] + "/access/protect").raise_for_status()
    assert client.post(url + "/suggest", json=body).status_code == 403
    assert len(calls) == 1


def test_rules_survive_workspace_backup_and_terminology_edits(client, base, tmp_path_factory, monkeypatch):
    import io
    import sqlite3
    import zipfile
    from contextlib import closing

    from cryptography.fernet import Fernet

    folder = tmp_path_factory.mktemp("rules")
    (folder / ".novelos-target").touch()
    monkeypatch.setenv("NOVEL_OS_BACKUP_DIR", str(folder))
    key = Fernet.generate_key()
    monkeypatch.setenv("NOVEL_OS_BACKUP_KEY", key.decode())
    release, _ = approved(client, path(base) + "/rules", {"rules": [RULE]})
    edit = client.post(LIB + "/" + release["universe_id"] + "/releases",
                       json={"base_release_id": release["id"], "config": {**release["config"], "name": "Edited"}})
    edit.raise_for_status()
    newer = edit.json()
    assert client.post(path(newer) + "/rules/review", json={}).json()["rules"][0]["key"] == RULE["key"]
    result = client.post("/api/setup/backup")
    assert result.is_success, result.text
    data = (folder / result.json()["archive"]).read_bytes()
    copy = folder / "review.db"
    with zipfile.ZipFile(io.BytesIO(Fernet(key).decrypt(data))) as archive:
        copy.write_bytes(archive.read("novel_os.db"))
    with closing(sqlite3.connect(copy.as_uri() + "?mode=ro", uri=True)) as db:
        saved, = db.execute("SELECT rules FROM universeruleset WHERE release_id = ?", (newer["id"],)).fetchone()
    assert json.loads(saved)[0]["title"] == RULE["title"]
