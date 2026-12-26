"""T07 automated adapter certification. No credential lookup, provider calls or installed CLIs required."""

import sys
from contextlib import nullcontext
from types import SimpleNamespace as NS

import pytest
from sqlmodel import Session, select

from core import llm_client as core
from core import model_catalog
from server import jobs, llm
from server.db import engine
from server.models import Agent, RoleDefault, Run
from server.routers import settings
from server.services import provider_capabilities as caps

URL = "/api/settings"
TEXT = settings.PROVIDER_IDS - settings.IMAGE_ONLY


@pytest.fixture(autouse=True)
def offline(monkeypatch):
    for name in ("NOVEL_OS_LLM", "NOVEL_OS_MODEL", "OLLAMA_API_KEY"):
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setattr(settings, "_probe_local_ollama", lambda _: False)
    monkeypatch.setattr(settings, "_last_test", {})
    monkeypatch.setattr(core.shutil, "which", lambda _: None)


def test_catalog_has_explicit_capabilities():
    assert TEXT | {"moonshot"} == caps.TEXT
    for p in settings.providers():
        operations = p["operations"]
        assert operations["text"] == (p["id"] in TEXT)
        assert operations["vision"] == ("model-dependent" if p["id"] in ("ollama", "openai") else "unsupported")
        assert operations["ocr"] == "unsupported"
        assert operations["embeddings"] == ("model-dependent" if p["id"] in ("ollama", "openai") else "unsupported")
        if p["id"] not in TEXT:
            with pytest.raises(llm.LLMError):
                llm.client_for(llm.Route(p["id"], ""))


@pytest.mark.parametrize("pid", sorted(TEXT | set(core.OPENAI_COMPAT_ALIASES)))
def test_every_adapter_routes_completion_and_stream(pid, monkeypatch):
    """Exercise real provider selection, model propagation and stream dispatch against fake transports."""
    cls = core.LLMClient
    model = "" if pid in caps.FIXED_MODEL else "test-model"
    monkeypatch.setattr(core.shutil, "which", lambda name: "/fake/" + name)

    def create(**kw):
        assert kw["model"] == model
        if kw.get("stream"):
            return [NS(choices=[NS(delta=NS(content=w))]) for w in ("yes", "!")]
        return NS(choices=[NS(message=NS(content="yes!"))])

    sdk = NS(chat=NS(completions=NS(create=create)),
             messages=NS(create=lambda **kw: NS(content=[NS(text="yes!")]),
                         stream=lambda **kw: nullcontext(NS(text_stream=["yes", "!"]))),
             models=NS(generate_content=lambda **kw: NS(text="yes!")),
             converse=lambda **kw: {"output": {"message": {"content": [{"text": "yes!"}]}}},
             converse_stream=lambda **kw: {"stream": [{"contentBlockDelta": {"delta": {"text": w}}}
                                                      for w in ("yes", "!")]})
    for name in ("openai_native", "openai_compatible", "anthropic", "bedrock", "azure_foundry", "gemini", "vertex"):
        monkeypatch.setattr(cls, "_build_" + name, lambda *a: sdk)
    monkeypatch.setattr(cls, "_build_azure", lambda self, deployment: (sdk, deployment))
    monkeypatch.setitem(sys.modules, "google.genai", NS(types=NS(GenerateContentConfig=NS)))

    def cli(self, *a):
        if pid == "claude_cli":
            cmd, _ = self._claude_cli_call("s", "u", stream=False)
        else:
            cmd, _ = self._cli_invocation(pid, "s", "u", stream=False)
        assert cmd[0] == "/fake/" + caps.CLI[pid]
        if model:
            assert model in cmd
        return "yes!"

    for prefix in ("cli", "claude_cli"):
        monkeypatch.setattr(cls, "_complete_" + prefix, cli)
        monkeypatch.setattr(cls, "_stream_" + prefix, lambda *a: iter(("yes", "!")))
    route = llm.Route(pid, model, base_url="https://endpoint.invalid/v1" if pid == "openai_compatible" else "",
                      api_key="private-key")
    client = llm.client_for(route, max_tokens=40)
    assert client.provider_name == pid and client.model == model and "private-key" not in repr(route)
    assert client.complete("s", "u") == "yes!"
    chunks = list(client.complete_stream("s", "u"))
    assert "".join(chunks) == "yes!"
    assert (len(chunks) == 1) == (caps.describe(pid)["streaming"] == "buffered")


@pytest.mark.parametrize(("pid", "output", "code", "status"), [
    ("codex_cli", "Logged in using ChatGPT", 0, "signed_in"),
    ("codex_cli", "Not logged in", 1, "signed_out"),
    ("claude_cli", '{"loggedIn":true,"email":"hidden"}', 0, "signed_in"),
    ("claude_cli", '{"loggedIn":false}', 1, "signed_out"),
    ("claude_cli", "hidden", 1, "unknown"),
])
def test_explicit_login_separate_from_discovery_and_request(client, monkeypatch, pid, output, code, status):
    monkeypatch.setattr(core.shutil, "which", lambda name: "/fake/" + name)
    monkeypatch.setenv("OPENAI_API_KEY", "hidden")
    calls = []

    def fake(cmd, **kw):
        calls.append(cmd)
        assert "hidden" not in kw["env"].values()
        return NS(returncode=code, stdout=output, stderr="")

    monkeypatch.setattr(core.subprocess, "run", fake)
    c = client.post(URL + "/connections", json={"provider": pid}).json()
    assert c["diagnostics"]["detection"] == "installed" and c["diagnostics"]["request"] == "untested"
    assert c["diagnostics"]["login"] == "unchecked" and not calls
    result = client.post(f"{URL}/connections/{c['id']}/login-status")
    assert result.json() == {"login": status}
    assert calls == [["/fake/codex", "login", "status"] if pid == "codex_cli" else
                     ["/fake/claude", "auth", "status", "--json"]]


def test_missing_binary_bad_model_and_failed_test_do_not_certify(client, monkeypatch):
    c = client.post(URL + "/connections", json={"provider": "codex_cli"}).json()
    path = f"{URL}/connections/{c['id']}"
    assert c["diagnostics"]["detection"] == "missing"
    assert client.post(path + "/test").json()["status"] == "missing"
    assert client.post(path + "/login-status").json()["login"] == "missing"
    assert client.get(path + "/models").json()["source"] == "unsupported"
    client.patch(path, json={"default_model": "claude-opus"})
    assert client.post(path + "/test").json()["status"] == "model_rejected"
    monkeypatch.setenv("NOVEL_OS_LLM", "fake")
    client.patch(path, json={"default_model": ""})
    assert client.post(path + "/test").json()["simulated"]
    assert client.get(URL + "/reachability").json()["state"] == "unknown"


def test_connection_diagnostic_resets_on_model_change(client, monkeypatch, permit_stub):
    permit_stub('studio', ('codex_cli', 'test', False))
    c = client.post(URL + "/connections", json={"provider": "codex_cli"}).json()
    path = URL + "/connections/" + c["id"]
    adapter = NS(model="sample", complete=lambda **kw: "example")
    monkeypatch.setattr(llm, "client_for", lambda *a, **kw: adapter)
    assert client.post(path + "/test").json()["ok"]
    assert settings._last_test["codex_cli"]["tested_model"] == "sample"
    changed = client.patch(path, json={"default_model": "different"}).json()
    assert changed["diagnostics"]["request"] == "untested"
    assert changed["diagnostics"]["tested_model"] == ""


def test_task_defaults_inherit_and_fail_closed_on_removed_connection(client, project, monkeypatch, permit_stub):
    permit_stub(project['id'], ('codex_cli', 'text', True))
    for pid in ("ollama", "codex_cli", "runway"):
        conn = client.post(URL + "/connections", json={"provider": pid}).json()
        if pid == "codex_cli":
            path = URL + "/connections/" + conn["id"]
    route = {"task": "check", "provider": "codex_cli", "model": "test"}
    assert client.put(URL + "/tasks", json={**route, "provider": "runway"}).status_code == 422
    assert client.put(URL + "/tasks", json=route).status_code == 200
    with Session(engine()) as s:
        a = Agent(project_id=project["id"], role="guardian", name="G")
        assert llm.resolve(s, a, task="chat").provider == "ollama"
        assert llm.resolve(s, a, task="check").source == "task"
        a.model = "mine"
        assert llm.resolve(s, a, task="check").model == "mine"
        role = RoleDefault(role="guardian", provider="openai")
        s.add(role)
        s.commit()
        assert llm.resolve(s, a, task="check").source == "role"
        a.provider = "claude_cli"
        assert llm.resolve(s, a, task="check").source == "agent"
        s.delete(role)
        s.commit()
    seen = []

    def work(_):
        with Session(engine()) as s:
            return {"text": llm.complete(s, "s", "u")[0]}

    def fake(route, limit):
        seen.append((route.provider, route.model))
        return NS(complete=lambda **kw: "ok", model=route.model, last_usage={})

    monkeypatch.setattr(llm, "client_for", fake)
    with Session(engine()) as s:
        r = Run(project_id=project["id"], task="check")
        s.add(r)
        s.commit()
        jobs._execute(r.id, project["id"], work)
    assert seen == [("codex_cli", "test")] and caps.active_task.get() == ""
    def preview(route, *args, **kwargs):
        seen.append((route.provider, route.model))
        yield "sample"

    monkeypatch.setattr(llm, "stream", preview)
    assert "sample" in client.post(URL + "/playground", json={"role": "guardian"}).text
    assert seen == [("codex_cli", "test")] * 2
    client.delete(path).raise_for_status()
    with Session(engine()) as s, pytest.raises(llm.LLMError, match="removed"):
        llm.resolve(s, task="check")
    client.put(URL + "/tasks", json={"task": "check"}).raise_for_status()
    with Session(engine()) as s:
        assert not s.exec(select(RoleDefault)).all()


def test_model_list_errors_and_context_limits_do_not_echo_payloads():
    for result in (None, [], {"data": [None]}, {"data": [{"id": 123}]}):
        response = model_catalog.list_models("openai", fetch=lambda *_, payload=result: payload)
        assert not response["ok"] and not response["models"]
    for detail, code in [("context_length_exceeded", "context_limit"), ("401", "auth_failed"),
                         ("429", "rate_limited"), ("unexpected", "failed")]:
        kind, message = caps.diagnostic(RuntimeError(detail + " private-data"))
        assert kind == code and "private-data" not in message


def test_cancel_stream_does_not_retry_or_switch_provider(client, project, monkeypatch, permit_stub):
    permit_stub(project['id'], ('codex_cli', 'text', False))
    seen = []

    def chunks(**kw):
        seen.append("first")
        yield "first"
        pytest.fail("continued after cancellation")

    monkeypatch.setattr(llm, "client_for", lambda *a: NS(provider_name="codex_cli", complete_stream=chunks))
    with Session(engine()) as s, pytest.raises(jobs.Cancelled):
        llm.complete_streaming(s, "s", "u", agent=Agent(project_id=project["id"], name="G", role="guardian"),
                               on_text=lambda _: stop())
    assert seen == ["first"]


def stop():
    raise jobs.Cancelled()
