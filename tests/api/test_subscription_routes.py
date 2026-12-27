"""Subscription route regression. Default transports here never launch a CLI."""

from types import SimpleNamespace

import pytest
from sqlmodel import Session, select

from core import llm_client as core
from server import jobs, llm
from server.agents import runtime
from server.db import engine
from server.models import Agent, Chapter, ChapterVersion, Message, Run
from server.services import dispatch_policy as policy

PING = "Reply only with PONG. Use no tools."
COUNT = "Write the integers 1 to 20 separated by spaces. No tools or other text."


@pytest.mark.parametrize("provider", ["codex_cli", "claude_cli"])
def test_subscription_stop_and_restart(client, project, monkeypatch, provider):
    monkeypatch.setattr(core, "find_cli", lambda binary: binary)
    monkeypatch.setattr(core.LLMClient, "_complete_once", lambda self, system, user: "PONG")

    def stream(self, system, user):
        if provider == "codex_cli":
            yield " ".join(map(str, range(1, 21)))  # final item only
        else:
            yield "1"
            yield " " + " ".join(map(str, range(2, 21)))

    monkeypatch.setattr(core.LLMClient, "complete_stream", stream)
    exercise_route(client, project["id"], monkeypatch, provider)


def exercise_route(client, pid, monkeypatch, provider):
    """Use the real job, authorization, persistence and chat paths with fixed inputs."""
    monkeypatch.setattr(runtime, "SYNC", True)
    monkeypatch.setattr(llm, "with_retry", lambda fn: fn())
    monkeypatch.delenv("NOVEL_OS_LLM", raising=False)
    monkeypatch.delenv("NOVEL_OS_MODEL", raising=False)
    monkeypatch.setenv("NOVEL_OS_NO_EMBED", "1")
    monkeypatch.setattr(runtime.ctx, "build", lambda *a, **kw: SimpleNamespace(system="", user=COUNT, meta=lambda: {}))
    model = "haiku" if provider == "claude_cli" else ""
    url = "/api/settings/usage/" + pid
    grant = {
        "provider": provider,
        "operation": "text",
        "billing": "subscription",
        "background": True,
        "manuscript": True,
        "source": True,
        "model": model,
        "task": "chat",
    }
    assert client.put(url, json={"revision": 0, "grants": [grant]}).is_success
    with Session(engine()) as s:
        agent = runtime.ensure_cast(s, pid)[0]
        agent.provider, agent.model = provider, model
        chapter = Chapter(project_id=pid, number=1, text="Unchanged")
        s.add(agent)
        s.add(chapter)
        s.commit()
        aid, cid = agent.id, chapter.id
        tid = runtime.chapter_thread(s, pid, 1).id
        s.commit()

    def ping(rid):
        with Session(engine()) as s:
            reply = runtime._complete(s, rid, s.get(Agent, aid), "", PING)
            return {"ok": reply.strip().upper() == "PONG"}

    first = runtime._submit(pid, "chat", ping, agent_id=aid, chapter=None, input={})
    deltas = []
    publish = runtime.events.publish

    def observe(project_id, event, payload):
        publish(project_id, event, payload)
        if project_id == pid and event == "message.delta":
            deltas.append(len(payload["body"]))
            if len(deltas) == 1:
                jobs.cancel(policy.current.get().run)

    monkeypatch.setattr(runtime.events, "publish", observe)
    stopped = runtime.run_task(pid, aid, "chat", thread_id=tid)
    retry = runtime.run_task(pid, aid, "chat", thread_id=tid)
    history = client.get(url).json()["history"]
    with Session(engine()) as s:
        runs = [s.get(Run, r.id) for r in (first, stopped, retry)]
        assert [r.status for r in runs] == ["done", "cancelled", "done"]
        assert runs[0].output["ok"]
        assert all((r.provider, r.model) == (provider, model) for r in runs)
        assert len(history) == 3
        attempts = {a["detail"]["run"]: a for a in history}
        assert [attempts[r.id]["status"] for r in runs] == ["completed", "interrupted", "completed"]
        for attempt in history:
            detail = attempt["detail"]
            assert detail["provider"] == provider and detail["billing"] == "subscription"
            assert detail["cost"] is None and detail["held"] == 0
        assert len(deltas) >= 2 and deltas[0] > 0
        partial = s.exec(select(Message).where(Message.run_id == stopped.id)).one().body
        assert partial.endswith("(stopped)") and partial.startswith("1")
        final = s.exec(select(Message).where(Message.run_id == retry.id)).one().body
        assert final.split() == list(map(str, range(1, 21)))
        assert s.get(Chapter, cid).text == "Unchanged"
        assert not s.exec(select(ChapterVersion)).all()
        return {
            "deltas": deltas,
            "runs": [
                {
                    "id": r.id,
                    "status": r.status,
                    "provider": r.provider,
                    "model": r.model,
                    "tokens_in": r.tokens_in,
                    "tokens_out": r.tokens_out,
                    "dispatch": attempts[r.id]["status"],
                }
                for r in runs
            ],
        }
