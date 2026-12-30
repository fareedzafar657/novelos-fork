"""No network, models or live receipts. Exercise the normal dispatch boundary."""

import hashlib
import json
from types import SimpleNamespace

import pytest
from sqlmodel import Session
from test_dispatch_policy import configure
from test_finding_scope import ask
from test_release_policy import approve, link, ok, publish, setup, source, submit
from test_source_isolation import REF, register

from server import llm
from server.db import engine
from server.models import Agent
from server.services import cited_answers


def managed(client, root, title, locator="p. 11"):
    data = ("Synthetic " + title).encode()
    fields = dict(REF, family="guide", title=title, storage="managed", filename="source.pdf",
                  locator=locator, destination="candidate", rights=["retain", "quote"],
                  digest=hashlib.sha256(data).hexdigest())
    return ok(register(client, root, fields, data))["id"]


def authorize(client, path, monkeypatch, generate):
    pid = path.split("/")[-2]
    with Session(engine()) as session:
        session.add(Agent(project_id=pid, role="researcher", name="Synthetic",
                          provider="ollama", model="fixture"))
        session.commit()
    configure(client, pid, [{"provider": "ollama", "model": "fixture", "operation": "text",
                             "billing": "local", "source": True, "manuscript": True}])
    adapter = SimpleNamespace(provider_name="ollama", model="fixture", last_usage={},
                              complete=generate, max_tokens=2048)
    monkeypatch.setattr(llm, "client_for", lambda *args: adapter)


def test_model_answer_and_revision_race(client, monkeypatch):
    url, root = setup(client)
    receipt = managed(client, root, "Registry")
    fact = submit(client, url, receipt, subject="Tern", attribute="badge", value="green only in summer")
    approve(client, url, fact)
    path = link(client, "Dock", publish(client, url))
    question = "Tern badge"
    original = ask(client, path, question)
    assert original["cited_answer"]["method"] == "record"
    assert not original["generation"]
    calls = []

    def generate(system, user):
        calls.append(user)
        assert "Registry" not in user and "p. 11" not in user
        records = json.loads(user)["records"]
        if len(calls) == 2:
            records[0]["value"] = "green"
        if len(calls) == 3:
            client.post(root + "/" + receipt + "/remove").raise_for_status()
        return json.dumps({"answer": "green only in summer", "steps": records})

    authorize(client, path, monkeypatch, generate)
    pack = ask(client, path, question)
    body = {"inquiry": {"query": question}, "confirmation": pack["generation"]["confirmation"]}
    for change in ({"query": "Tern age"}, {"chapter": 1}, {"perspective": "reader"}):
        altered = {**body, "inquiry": {**body["inquiry"], **change}}
        assert client.post(path + "/answer", json=altered).status_code == 409
    assert not calls
    valid = ok(client.post(path + "/answer", json=body))["cited_answer"]
    assert valid["method"] == "model"
    step, = valid["steps"]
    assert step["claim"] == fact["id"] and "Registry" in step["locator"]
    invalid = client.post(path + "/answer", json=body)
    assert invalid.status_code == 422 and "green" not in invalid.text
    stale = client.post(path + "/answer", json=body)
    assert stale.status_code == 409 and "green" not in stale.text
    assert "cited_answer" not in ask(client, path, question)
    assert len(calls) == 3


def test_reference_only_is_never_dispatched(client, monkeypatch):
    url, root = setup(client)
    fact = submit(client, url, source(client, root, "Atlas"))
    approve(client, url, fact)
    path = link(client, "Reference", publish(client, url))
    authorize(client, path, monkeypatch, lambda **kw: pytest.fail("Unexpected request"))
    pack = ask(client, path, "Arch name")
    assert pack["cited_answer"]["answer"] == "East Arch" and not pack["generation"]
    body = {"inquiry": {"query": "Arch name"}, "confirmation": "forged"}
    assert client.post(path + "/answer", json=body).status_code == 409


def test_approval_cannot_follow_a_route_change_or_revocation(client, monkeypatch):
    url, root = setup(client)
    fact = submit(client, url, managed(client, root, "Names"))
    approve(client, url, fact)
    path = link(client, "Dictionary", publish(client, url))
    authorize(client, path, monkeypatch, lambda **kw: pytest.fail("Unexpected request"))
    pack = ask(client, path, "Arch name")
    body = {"inquiry": {"query": "Arch name"}, "confirmation": pack["generation"]["confirmation"]}
    assert not ask(client, path, "Arch name", candidate="Private draft")["generation"]
    with monkeypatch.context() as patched:
        for route in (llm.Route("ollama", "fixture", "https://example.org"),
                      llm.Route("ollama", "fixture", "http://127.0.0.1:5566"), llm.Route("openai", "fixture")):
            patched.setattr(llm, "resolve", lambda *args, current=route, **kw: current)
            assert client.post(path + "/answer", json=body).status_code == 409
    configure(client, path.split("/")[-2], [], revision=1)
    assert client.post(path + "/answer", json=body).status_code == 409


def test_strict_citation_alignment():
    steps = [{"subject": "Hall", "attribute": "owner", "value": "Elm", "claim": "a"},
             {"subject": "Elm", "attribute": "house", "value": "Lake", "claim": "b"}]
    answer = {"answer": "Lake", "steps": steps}
    records = cited_answers.records(answer)
    draft = {"answer": "Lake", "steps": records}
    valid = json.dumps(draft)
    assert cited_answers.faithful(valid, answer)
    for bad in [None, "[]", valid + " extra", '{"answer":"fake",' + valid[1:],
                json.dumps({**draft, "answer": "Lake in winter"}),
                json.dumps({**draft, "locator": "p. 99"})]:
        assert not cited_answers.faithful(bad, answer)
    for bad_steps in [records[:1], records[::-1], records + records, [records[0], dict(records[1], cite="a")],
                      [dict(records[0], value="Elm?"), records[1]]]:
        assert not cited_answers.faithful(json.dumps({**draft, "steps": bad_steps}), answer)


def test_generation_preserves_resolved_path_even_when_handles_sort_backwards(monkeypatch):
    answer = {"answer": "West", "steps": [
        {"subject": "Jet", "attribute": "mentor", "value": "Fern", "claim": "z"},
        {"subject": "Fern", "attribute": "district", "value": "West", "claim": "a"},
    ]}
    route = llm.Route("ollama", "trial")
    monkeypatch.setattr(cited_answers.access, "legacy_only", lambda *args: None)
    monkeypatch.setattr(cited_answers, "_plan", lambda *args: (None, route, "confirmed"))
    monkeypatch.setattr(llm, "client_for", lambda *args: SimpleNamespace(provider_name="ollama", model="trial"))
    payloads = []

    def capture(adapter, route, system, user, **kwargs):
        payloads.append(json.loads(user))
        return "{}"

    monkeypatch.setattr(llm, "request_text", capture)
    cited_answers.generate(None, "book", SimpleNamespace(query="Jet’s mentor’s district"), answer, "confirmed")
    rows = cited_answers.records(answer)
    assert payloads == [{"question": "Jet’s mentor’s district", "records": rows,
                         "path": [{"from": "Jet", "destination": "Fern"},
                                  {"from": "Fern", "destination": "West"}]}]
    reverse = {"steps": [
        {"subject": "Zia", "attribute": "student_of", "value": "Oak", "claim": "b"},
        {"subject": "Rem", "attribute": "student_of", "value": "Zia", "claim": "c"},
    ]}
    question = SimpleNamespace(query="Who studied under a student of Oak?")
    cited_answers.generate(None, "book", question, reverse, "confirmed")
    assert payloads[-1]["path"] == [{"from": "Oak", "destination": "Zia"},
                                    {"from": "Zia", "destination": "Rem"}]
    assert payloads[-1]["records"] == cited_answers.records(reverse)


def test_response_format_is_local_to_the_citation_client(monkeypatch):
    monkeypatch.setenv("NOVEL_OS_LLM", "ollama")
    sent = []

    def reply(**kwargs):
        sent.append(kwargs)
        return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="{}"))])

    route = llm.Route("ollama", "fixture", "http://127.0.0.1:55439")
    for structured in (True, False):
        client = llm.client_for(route, 2048)
        monkeypatch.setattr(client._backend.chat.completions, "create", reply)
        if structured:
            client.response_format = cited_answers.FORMAT
        assert client._complete_once("system", "question") == "{}"
    schema = sent[0]["response_format"]["json_schema"]["schema"]
    step = schema["properties"]["steps"]["items"]
    assert set(step["required"]) == {"subject", "attribute", "value", "cite"}
    assert step["properties"]["cite"] == {"type": "string"}
    assert "response_format" not in sent[1]


def test_generation_vocabulary_is_per_request_and_keeps_decoys():
    rows = [{"subject": "Cove", "attribute": "pilot", "value": "Ari", "cite": "abc"},
            {"subject": "Ari", "attribute": "home", "value": "Reef", "cite": "xyz"}]
    fmt = cited_answers.evidence_format(rows)
    fields = fmt["json_schema"]["schema"]["properties"]
    # Exclude only the intermediate join. Either endpoint or abstention
    # remains possible without consulting a gold answer or direction.
    assert fields["answer"]["enum"] == ["", "Cove", "Reef"]
    backwards = cited_answers.evidence_format(rows[::-1])["json_schema"]["schema"]
    assert backwards["properties"]["answer"] == fields["answer"]
    steps = fields["steps"]
    assert steps["enum"] == [rows]
    assert rows[::-1] not in steps["enum"]
    assert [rows[0], rows[0]] not in steps["enum"]
    with pytest.raises(ValueError):
        cited_answers.evidence_format(rows * 2)
    assert "xyz" not in str(cited_answers.evidence_format(rows[:1]))
    assert "enum" not in str(cited_answers.FORMAT)
