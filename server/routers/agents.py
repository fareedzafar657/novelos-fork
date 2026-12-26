"""The cast: agents, chapter assignment, runs, tasks and the chapter pipeline."""

from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel
from sqlalchemy import select as sa_select
from sqlmodel import Session, col, select

from .. import events, jobs
from ..agents import runtime
from ..agents.context import DEFAULT_TASK
from ..db import get_session
from ..llm import LLMError, resolve
from ..models import Agent, Chapter, Message, Project, Run, Thread
from ..providers_guard import check_provider
from ..services import access, provider_capabilities
from ..services.review_policy import Grants
from ..services.revisions import WriteGuard, guard

router = APIRouter(tags=["agents"])

Autonomy = Literal["ask", "autopilot"]
CORE_ROLES = ("architect", "scribe", "editor", "guardian", "curator", "researcher")
ROLES = (*CORE_ROLES, "custom")


class AgentIn(BaseModel):
    role: str = "custom"
    name: str
    brief: str = ""
    provider: str = ""
    model: str = ""
    temperature: float = 0.7
    use_voice_dna: bool = True
    autonomy: Autonomy = "ask"
    grants: Grants = Grants()
    enabled: bool = True


class AgentPatch(BaseModel):
    name: str | None = None
    brief: str | None = None
    provider: str | None = None
    model: str | None = None
    temperature: float | None = None
    use_voice_dna: bool | None = None
    autonomy: Autonomy | None = None
    grants: Grants | None = None
    enabled: bool | None = None


class AgentOut(BaseModel):
    id: str
    role: str
    name: str
    brief: str
    provider: str
    model: str
    model_line: str
    route_provider: str = ""  # effective provider, for the brand icon
    temperature: float
    use_voice_dna: bool
    grants: Grants
    autonomy: str
    enabled: bool
    status: str  # idle | writing | objection
    chapters: list[int]


class RunOut(BaseModel):
    id: str
    agent_id: str | None
    task: str
    chapter: int | None
    status: str
    error: str
    provider: str
    model: str
    tokens_in: int
    tokens_out: int
    output: dict
    created_at: str
    finished_at: str | None
    retryable: bool = False  # a failed run the UI may offer to re-submit
    resume_count: int = 0


class TaskIn(WriteGuard):
    task: str
    chapter: int | None = None
    instruction: str = ""


class AssigneeIn(WriteGuard):
    agent_id: str | None = None


class AutonomyIn(BaseModel):
    autonomy: Autonomy


class PipelineIn(WriteGuard):
    steps: list[str] | None = None


def _run_base(ch: Chapter, body: WriteGuard | None) -> tuple[str, int]:
    if body and (body.chapter_id not in (None, ch.id) or body.expected_revision not in (None, ch.revision)):
        raise HTTPException(409, "Chapter changed. Review the saved copy before running the agent.")
    return ch.id, ch.revision


def _project(s: Session, pid: str) -> Project:
    p = s.get(Project, pid)
    if not p:
        raise HTTPException(404, "Project not found")
    return p


def _agent(s: Session, pid: str, aid: str) -> Agent:
    a = s.get(Agent, aid)
    if not a or a.project_id != pid:
        raise HTTPException(404, "Agent not found")
    return a


def _chapter(s: Session, pid: str, n: int) -> Chapter:
    ch = runtime.get_chapter(s, pid, n)
    if not ch:
        raise HTTPException(404, "Chapter not found")
    return ch


def run_out(r: Run, *, protected: bool = False) -> RunOut:
    if protected:
        return RunOut(id=r.id, agent_id=r.agent_id, task=r.task, chapter=r.chapter, status=r.status,
                      error=access.UNAVAILABLE if r.status == "failed" else "", provider="", model="",
                      tokens_in=0, tokens_out=0, output={}, created_at=r.created_at.isoformat(),
                      finished_at=r.finished_at.isoformat() if r.finished_at else None, retryable=False)
    return RunOut(id=r.id, agent_id=r.agent_id, task=r.task, chapter=r.chapter, status=r.status, error=r.error,
                  provider=r.provider, model=r.model, tokens_in=r.tokens_in, tokens_out=r.tokens_out,
                  output=r.output or {}, created_at=r.created_at.isoformat(),
                  finished_at=r.finished_at.isoformat() if r.finished_at else None,
                  retryable=r.status == "failed" and jobs.can_retry(r), resume_count=r.resume_count)


def _check_text(provider: str, model: str) -> None:
    if provider:
        try:
            provider_capabilities.validate(provider, model or "")
        except LLMError as exc:
            raise HTTPException(422, str(exc)) from exc


def _model_line(s: Session, a: Agent) -> tuple[str, str]:
    """The role's usual task. A specific run can use a different task default."""
    try:
        route = resolve(s, a, task=DEFAULT_TASK.get(a.role, "chat"))
    except LLMError:
        return "Task connection unavailable", ""
    if a.provider or a.model:
        return " · ".join(x for x in [a.provider, a.model] if x), (route.provider if route else a.provider)
    if route:
        label = {"task": "Task default", "role": "Role default"}.get(route.source, "Studio default")
        return label + " · " + " · ".join(x for x in [route.provider, route.model] if x), route.provider
    return "Studio default", ""


def _outs(s: Session, pid: str, agents: list[Agent]) -> list[AgentOut]:
    chapters: dict[str, list[int]] = {}
    for aid, n in s.exec(select(Chapter.assigned_agent_id, Chapter.number)
                         .where(Chapter.project_id == pid, Chapter.assigned_agent_id != None)  # noqa: E711
                         .order_by(col(Chapter.number))).all():
        if aid is None:  # the query above excludes unassigned chapters
            continue
        chapters.setdefault(aid, []).append(n)
    busy = set(s.exec(select(Run.agent_id).where(col(Run.project_id) == pid, col(Run.status).in_(("queued", "running")))).all())
    objecting: set[str] = set()
    threads = [t.id for t in s.exec(select(Thread).where(Thread.project_id == pid)).all()]
    if threads:
        for m in s.exec(select(Message).where(col(Message.thread_id).in_(threads), col(Message.intent) == "objection")).all():
            if m.actions and m.sender.startswith("agent:"):
                objecting.add(m.sender[6:])
    line_cache: dict[str, tuple[str, str]] = {}
    out = []
    for a in agents:
        key = f"{a.role}|{a.provider}|{a.model}"
        if key not in line_cache:
            line_cache[key] = _model_line(s, a)
        status = "writing" if a.id in busy else "objection" if a.id in objecting else "idle"
        out.append(AgentOut(id=a.id, role=a.role, name=a.name, brief=a.brief, provider=a.provider, model=a.model,
                            model_line=line_cache[key][0], route_provider=line_cache[key][1], temperature=a.temperature, use_voice_dna=a.use_voice_dna,
                            grants=Grants.model_validate(a.grants), autonomy=a.autonomy, enabled=a.enabled, status=status, chapters=chapters.get(a.id, [])))
    return out


@router.get("/projects/{pid}/agents", response_model=list[AgentOut])
def list_agents(pid: str, s: Session = Depends(get_session)):
    _project(s, pid)
    return _outs(s, pid, runtime.ensure_cast(s, pid))


@router.post("/projects/{pid}/agents", response_model=AgentOut, status_code=201)
def create_agent(pid: str, body: AgentIn, s: Session = Depends(get_session)):
    _project(s, pid)
    if body.role not in ROLES:
        raise HTTPException(422, f"role must be one of {', '.join(ROLES)}")
    if not body.name.strip():
        raise HTTPException(422, "Give the agent a name")
    runtime.ensure_cast(s, pid)
    data = body.model_dump()
    data["provider"] = check_provider(data.get("provider") or "")
    _check_text(data["provider"], data["model"])
    a = Agent(project_id=pid, **data)
    s.add(a)
    s.commit()
    s.refresh(a)
    return _outs(s, pid, [a])[0]


@router.patch("/projects/{pid}/agents/{aid}", response_model=AgentOut)
def update_agent(pid: str, aid: str, body: AgentPatch, s: Session = Depends(get_session)):
    a = _agent(s, pid, aid)
    patch = body.model_dump(exclude_unset=True)
    if "grants" in patch and body.grants is None:
        raise HTTPException(422, "Specify the permissions to update.")
    if body.grants is not None:
        patch["grants"] = {**a.grants, **body.grants.model_dump(exclude_unset=True)}
    if "provider" in patch and patch["provider"] is not None:
        patch["provider"] = check_provider(patch["provider"])
    if "provider" in patch or "model" in patch:
        _check_text(patch.get("provider", a.provider), patch.get("model", a.model))
    if patch.get("enabled") is False:
        access.retire(s, pid, aid)
    for k, v in patch.items():
        setattr(a, k, v)
    s.add(a)
    s.commit()
    s.refresh(a)
    events.publish(pid, "agent.updated", {"id": aid})
    return _outs(s, pid, [a])[0]


@router.delete("/projects/{pid}/agents/{aid}", status_code=204)
def delete_agent(pid: str, aid: str, s: Session = Depends(get_session)):
    a = _agent(s, pid, aid)
    if a.role in CORE_ROLES:
        same = s.exec(select(Agent.id).where(Agent.project_id == pid, Agent.role == a.role, Agent.id != aid)).first()
        if not same:
            raise HTTPException(409, f"This is the only {a.role}. Add another {a.role} before deleting it.")
    access.retire(s, pid, aid)
    for ch in s.exec(select(Chapter).where(Chapter.assigned_agent_id == aid, Chapter.project_id == pid)).all():
        guard(s, ch, None, "unassign")
        ch.assigned_agent_id = None
        s.add(ch)
    s.delete(a)
    s.commit()
    events.publish(pid, "agent.updated", {"id": aid})


@router.put("/projects/{pid}/agents-autonomy", response_model=list[AgentOut])
def set_autonomy(pid: str, body: AutonomyIn, s: Session = Depends(get_session)):
    """The room's 'Ask before acting / Autopilot' switch: applies to the whole cast."""
    agents = runtime.ensure_cast(s, pid)
    for a in agents:
        a.autonomy = body.autonomy
        s.add(a)
    s.commit()
    return _outs(s, pid, agents)


@router.put("/projects/{pid}/chapters/{n}/assignee")
def set_assignee(pid: str, n: int, body: AssigneeIn, s: Session = Depends(get_session)):
    ch = _chapter(s, pid, n)
    if body.agent_id:
        _agent(s, pid, body.agent_id)
    if not guard(s, ch, body, "assign"):
        return {"number": n, "assigned_agent_id": ch.assigned_agent_id}
    ch.assigned_agent_id = body.agent_id
    s.add(ch)
    s.commit()
    events.publish(pid, "chapter.updated", {"number": n})
    events.publish(pid, "agent.updated", {"id": body.agent_id})
    return {"number": n, "assigned_agent_id": ch.assigned_agent_id}


@router.post("/projects/{pid}/agents/{aid}/run", response_model=RunOut, status_code=202)
def start_task(pid: str, aid: str, body: TaskIn, s: Session = Depends(get_session)):
    access.legacy_only(s, pid)
    a = _agent(s, pid, aid)
    if body.task not in runtime.TASKS:
        raise HTTPException(422, f"task must be one of {', '.join(runtime.TASKS)}")
    target = _run_base(_chapter(s, pid, body.chapter), body) if body.chapter is not None else None
    return run_out(runtime.run_task(pid, a.id, body.task, body.chapter, body.instruction, target_base=target))


@router.post("/projects/{pid}/chapters/{n}/tasks/{task}", response_model=RunOut, status_code=202)
def start_chapter_task(pid: str, n: int, task: str, body: TaskIn | None = None, s: Session = Depends(get_session)):
    """Plan / Draft / Edit / Check buttons: the right agent for the chapter picks it up."""
    access.legacy_only(s, pid)
    target = _run_base(_chapter(s, pid, n), body)
    if task not in runtime.TASKS:
        raise HTTPException(422, "Unknown task")
    a = runtime.pick_agent(s, pid, task, n)
    if not a:
        raise HTTPException(409, f"No enabled agent can {task}")
    return run_out(runtime.run_task(pid, a.id, task, n, body.instruction if body else "", target_base=target))


@router.post("/projects/{pid}/chapters/{n}/pipeline", response_model=RunOut, status_code=202)
def pipeline(pid: str, n: int, body: PipelineIn | None = None, s: Session = Depends(get_session)):
    access.legacy_only(s, pid)
    target = _run_base(_chapter(s, pid, n), body)
    try:
        return run_out(runtime.start_pipeline(s, pid, n, body.steps if body else None, target_base=target))
    except ValueError as e:
        raise HTTPException(409, str(e)) from e


@router.get("/projects/{pid}/room/chapters")
def room_chapters(pid: str, s: Session = Depends(get_session)):
    """Light chapter list for the room's chapter switcher (read-only view of the manuscript)."""
    _project(s, pid)
    fields = sa_select(col(Chapter.id), col(Chapter.revision), col(Chapter.number), col(Chapter.title),
                       col(Chapter.status), col(Chapter.assigned_agent_id))
    rows = s.execute(fields.where(col(Chapter.project_id) == pid).order_by(col(Chapter.number)))
    return [dict(row) for row in rows.mappings()]


@router.get("/projects/{pid}/runs", response_model=list[RunOut])
def list_runs(pid: str, chapter: int | None = None, agent_id: str | None = None, limit: int = 50,
              s: Session = Depends(get_session)):
    q = select(Run).where(Run.project_id == pid)
    if chapter is not None:
        q = q.where(Run.chapter == chapter)
    if agent_id:
        q = q.where(Run.agent_id == agent_id)
    protected = access.policy(s, pid) is not None
    return [run_out(r, protected=protected) for r in s.exec(q.order_by(col(Run.created_at).desc()).limit(min(limit, 200))).all()]


@router.get("/projects/{pid}/runs/{rid}", response_model=RunOut)
def read_run(pid: str, rid: str, s: Session = Depends(get_session)):
    r = s.get(Run, rid)
    if not r or r.project_id != pid:
        raise HTTPException(404, "Run not found")
    return run_out(r, protected=access.policy(s, pid) is not None)


@router.post("/projects/{pid}/runs/{rid}/retry", response_model=RunOut)
def retry_run(pid: str, rid: str, s: Session = Depends(get_session)):
    """Re-submit a failed run with the same input. The new run continues from the old run's
    checkpoint when it saved one (a failed draft keeps its finished beats)."""
    access.legacy_only(s, pid)
    r = s.get(Run, rid)
    if not r or r.project_id != pid:
        raise HTTPException(404, "Run not found")
    if r.status != "failed":
        raise HTTPException(409, "Only a failed run can be retried")
    if not jobs.can_retry(r):
        raise HTTPException(409, "This run cannot be retried from here. Start it again from its screen.")
    return run_out(jobs.retry(r, inline=runtime.SYNC))


@router.post("/projects/{pid}/runs/{rid}/cancel", response_model=RunOut)
def cancel_run(pid: str, rid: str, s: Session = Depends(get_session)):
    """Stop a run. Queued runs are cancelled at once; running ones stop at their next checkpoint
    (between steps, or mid-stream for chat replies)."""
    r = s.get(Run, rid)
    if not r or r.project_id != pid:
        raise HTTPException(404, "Run not found")
    if r.status in ("queued", "running"):
        jobs.cancel(rid)
        s.expire_all()
        r = s.get(Run, rid)
        if r is None:
            raise HTTPException(404, "Run not found")
    return run_out(r, protected=access.policy(s, pid) is not None)


@router.get("/projects/{pid}/chapters/{n}/agent-status")
def chapter_status(pid: str, n: int, s: Session = Depends(get_session)):
    """Everything the writing screen's agent rail needs in one request."""
    _chapter(s, pid, n)
    agents = {a.id: a for a in runtime.ensure_cast(s, pid)}
    runs = list(s.exec(select(Run).where(Run.project_id == pid, Run.chapter == n)
                       .order_by(col(Run.created_at).desc()).limit(60)).all())
    protected = access.policy(s, pid) is not None
    stages = []
    for task in runtime.PIPELINE:
        r = next((x for x in runs if x.task == task or (task == "edit" and x.task == "revise")), None)
        a = (agents.get(r.agent_id) if r and r.agent_id else None) or runtime.pick_agent(s, pid, task, n)
        stages.append({"task": task, "agent_id": a.id if a else None, "agent_name": a.name if a else "",
                       "role": a.role if a else "", "status": r.status if r else "idle",
                       "review": (r.output or {}).get("status", "INCOMPLETE") if (
                           task == "check" and r and not protected and r.status in ("done", "failed", "cancelled")
                       ) else None,
                       "run_id": r.id if r else None, "error": r.error if r and not protected else "",
                       "retryable": bool(not protected and r and r.status == "failed" and jobs.can_retry(r))})
    t = runtime.chapter_thread(s, pid, n)
    obj = s.exec(select(Message).where(Message.thread_id == t.id, Message.intent == "objection")
                 .order_by(col(Message.created_at).desc())).first()
    last = next((r for r in runs if (r.output or {}).get("context")), None)
    if protected:
        last = obj = None
    c = (last.output or {}).get("context", {}) if last else {}
    return {
        "thread_id": t.id,
        "stages": stages,
        "objection": None if not obj else {"id": obj.id, "body": obj.body, "sender": obj.sender,
                                           "actions": obj.actions, "created_at": obj.created_at.isoformat()},
        "context": {"memories": c.get("memories", 0), "tokens": c.get("tokens", 0), "codex": c.get("codex", []),
                    "run_id": last.id if last else None, "task": last.task if last else None},
    }
