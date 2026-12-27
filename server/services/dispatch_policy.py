"""Last-mile authorisation. Each attempted disclosure has its own short transaction.

Amounts are integer micro-USD. Never hold a database lock across provider I/O.
An unfinished reservation stays charged until reviewed, even after a crash.
"""

from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import timedelta
from typing import Literal
from urllib.parse import urlsplit

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import text
from sqlmodel import Session, col, select

from core.llm_client import LLMError

from ..db import engine
from ..models import DispatchAttempt, DispatchConfig, Project, Run
from ..models.base import now
from . import access
from . import provider_capabilities as caps

STUDIO = "studio"
MAX_AMOUNT = 10**12


class Denied(LLMError):
    pass


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Grant(Strict):
    provider: str = Field(min_length=1, max_length=100)
    operation: Literal["text", "test", "playground", "embedding", "image", "audio", "web", "vision", "translation"]
    model: str = Field(default="", max_length=200)
    task: str = Field(default="", max_length=80)
    background: bool = False
    manuscript: bool = False
    source: bool = False
    billing: Literal["metered", "subscription", "local", "free"] = "metered"
    # Fixed per-request ceiling, or input/output micro-USD per million tokens.
    fixed: int = Field(default=0, ge=0, le=MAX_AMOUNT)
    input_rate: int = Field(default=0, ge=0, le=MAX_AMOUNT)
    output_rate: int = Field(default=0, ge=0, le=MAX_AMOUNT)

    @model_validator(mode="after")
    def valid(self):
        if self.operation == "translation" and (not self.model.strip() or self.provider not in caps.TEXT
                                                or self.background or not (self.manuscript or self.source)
                                                or self.task not in ("", "translation")):
            raise ValueError("Approve an interactive translation model and content category.")
        if self.operation == "vision" and (not self.model.strip() or self.provider not in ("ollama", "openai")
                                           or not self.source or self.background):
            raise ValueError("Vision requires an exact model and interactive source permission.")
        if self.billing == "subscription" and (self.provider not in caps.CLI or self.operation not in
                                                ("text", "test", "playground", "translation")):
            raise ValueError("Only subscription CLI text routes qualify.")
        if self.billing == "local" and self.provider != "ollama":
            raise ValueError("Only loopback Ollama can use local billing.")
        if self.billing == "free" and (self.operation != "web" or self.provider not in ("duckduckgo", "browser")):
            raise ValueError("Free billing is for unmetered web access only.")
        if self.billing == "metered" and self.fixed and (self.input_rate or self.output_rate):
            raise ValueError("Choose per-call or token pricing.")
        if self.billing == "metered" and not self.fixed and not (
            self.operation in ("text", "test", "playground", "translation") and self.model and self.input_rate and self.output_rate
        ):
            raise ValueError("Set a positive per-call ceiling or both token prices and an exact model.")
        return self


class Limit(Strict):
    period: Literal["day", "week", "month"]
    amount: int = Field(gt=0, le=MAX_AMOUNT)
    provider: str = ""
    agent: str = ""
    task: str = ""
    mode: Literal["", "background", "interactive"] = ""

    def matches(self, d: dict) -> bool:
        return all(not v or v == d[k] for k, v in self.model_dump(exclude={"period", "amount"}).items())


class Policy(Strict):
    revision: int = Field(ge=0)
    grants: list[Grant] = Field(default_factory=list, max_length=200)
    limits: list[Limit] = Field(default_factory=list, max_length=200)
    override: str = ""  # id of a denied request; never relaxes permissions or missing limits

    @model_validator(mode="after")
    def unique(self):
        if len({(g.provider, g.operation, g.task, g.background) for g in self.grants}) != len(self.grants):
            raise ValueError("Duplicate route in this mode.")
        return self


@dataclass(frozen=True)
class Job:
    project: str
    run: str
    agent: str = ""


current: ContextVar[Job | None] = ContextVar("dispatch_job", default=None)


@contextmanager
def locked(scope: str):
    with Session(engine(), expire_on_commit=False) as s:
        if engine().dialect.name == "sqlite":
            s.execute(text("BEGIN IMMEDIATE"))
        else:
            # Also serializes the first write, when there is no configuration row yet.
            s.execute(text("SELECT pg_advisory_xact_lock(hashtext(:scope))"), {"scope": scope})
        if scope != STUDIO and not s.get(Project, scope):
            raise HTTPException(404, "Project not found")
        yield s
        s.commit()


def read(s: Session, scope: str) -> Policy:
    row = s.get(DispatchConfig, scope)
    return Policy(**row.rules, revision=row.revision) if row else Policy(revision=0)


def save(scope: str, policy: Policy) -> Policy:
    with locked(scope) as s:
        old = read(s, scope)
        if old.revision != policy.revision:
            raise HTTPException(409, "Permissions changed. Reload before editing.")
        if policy.override:
            denied = s.get(DispatchAttempt, policy.override)
            if not denied or denied.scope != scope or denied.status != "denied" or (
                denied.detail.get("reason") != "Budget exceeded" or denied.detail.get("override_used")
            ):
                raise HTTPException(422, "Choose a budget denial in this workspace.")
        row = s.get(DispatchConfig, scope) or DispatchConfig(scope=scope)
        row.revision += 1
        row.rules = policy.model_dump(exclude={"revision"})
        s.add(row)
        return policy.model_copy(update={"revision": row.revision})


def periods():
    day = now().replace(hour=0, minute=0, second=0, microsecond=0)
    return {"day": day, "week": day - timedelta(days=day.weekday()), "month": day.replace(day=1)}


def totals(s: Session, scope: str, limits: list[Limit]) -> list[int]:
    since = periods()
    sums = [0] * len(limits)
    if limits:
        rows = s.exec(select(DispatchAttempt).where(DispatchAttempt.scope == scope,
            DispatchAttempt.status != "denied", DispatchAttempt.created_at >= min(since.values())))
        for row in rows:
            d = row.detail
            for i, limit in enumerate(limits):
                if (row.created_at.replace(tzinfo=None) >= since[limit.period].replace(tzinfo=None)
                        and limit.matches(d)):
                    sums[i] += d["held"]
    return sums


def dashboard(s: Session, scope: str) -> dict:
    if scope != STUDIO and not s.get(Project, scope):
        raise HTTPException(404, "Project not found")
    policy = read(s, scope)
    rows = s.exec(select(DispatchAttempt).where(DispatchAttempt.scope == scope)
                  .order_by(col(DispatchAttempt.created_at).desc()).limit(100)).all()
    return {"policy": policy, "spent": totals(s, scope, policy.limits), "history": rows}


def price(rate_in: int, rate_out: int, incoming: int, outgoing: int) -> int:
    return (rate_in * incoming + rate_out * outgoing + 999999) // 1000000


def _authorize(s: Session, scope: str, d: dict, local: bool) -> str:
    policy = read(s, scope)
    d["revision"] = policy.revision
    if scope != STUDIO and access.policy(s, scope):
        return access.UNAVAILABLE
    choices = [g for g in policy.grants if g.provider == d["provider"] and g.operation == d["operation"]
               and g.background == (d["mode"] == "background") and (not g.task or g.task == d["task"])]
    if not choices:
        return "Route or execution mode not approved"
    g = max(choices, key=lambda x: bool(x.task))
    if g.model and g.model != d["model"]:
        return "Model not approved"
    if g.billing == "local" and (not local or "cloud" in d["model"].casefold()):
        return "Local route required"
    if (d["manuscript"] and not g.manuscript) or (d["source"] and not g.source):
        return "Content category not approved"
    d["billing"] = g.billing
    if g.billing != "metered":
        if g.billing in ("free", "local"):
            d["cost"] = 0
        return ""
    d.update(input_rate=g.input_rate, output_rate=g.output_rate, fixed=g.fixed)
    estimate = g.fixed or price(g.input_rate, g.output_rate, d["input_bound"], d["output_bound"])
    d["estimate"] = estimate
    applicable = [limit for limit in policy.limits if limit.matches(d)]
    if not applicable:
        return "Metered spending limit required"
    for limit, used in zip(applicable, totals(s, scope, applicable), strict=True):
        if used + estimate > limit.amount:
            prior = s.get(DispatchAttempt, policy.override) if policy.override else None
            if not (prior and prior.scope == scope and prior.status == "denied"
                    and prior.detail.get("reason") == "Budget exceeded" and not prior.detail.get("override_used")
                    and all(prior.detail[k] == d[k] for k in
                            ("provider", "model", "operation", "task", "agent", "mode", "estimate"))):
                return "Budget exceeded"
            prior.detail = {**prior.detail, "override_used": True}
            row = s.get(DispatchConfig, scope)
            if row is None:
                raise Denied("Configuration changed.")
            row.rules = {**row.rules, "override": ""}
            row.revision += 1
            d["override"] = prior.id
            break
    d["held"] = estimate
    return ""


@contextmanager
def attempt(provider: str, operation: str, *, project: str = "", model: str = "", task: str = "",
            agent: str = "", background: bool = False, base: str = "", input_bytes: int = 0,
            output_bound: int = 0, manuscript: bool = True, source: bool = True):
    job = current.get()
    if job and project and job.project != project:
        raise Denied("Project changed before dispatch.")
    scope = project or (job.project if job else STUDIO)
    if operation not in ("test", "playground") and scope == STUDIO and not (operation in ("vision", "translation") and project == STUDIO and not manuscript):
        raise Denied("Project scope required.")
    d: dict = {"provider": provider, "operation": operation, "model": model, "task": task or caps.active_task.get() or operation,
             "agent": agent or (job.agent if job else ""), "run": job.run if job else "",
             "mode": "background" if job or background else "interactive", "manuscript": manuscript, "source": source,
             "input_bound": input_bytes + 128, "output_bound": output_bound, "billing": "unknown",
             "estimate": None, "cost": None, "held": 0}
    endpoint = urlsplit(base)
    local = endpoint.scheme in ("http", "https") and endpoint.hostname in ("localhost", "127.0.0.1", "::1")
    with locked(scope) as s:
        if job:
            from ..jobs import check
            check(job.run)
        reason = _authorize(s, scope, d, local)
        # Record the authorized route before I/O. A cancelled stream never returns
        # a completion to the agent, but its run still needs a provider identity.
        if not reason and job and operation == "text" and agent:
            run = s.get(Run, job.run)
            if run and run.project_id == scope and run.agent_id == agent:
                run.provider, run.model = provider, model
                s.add(run)
        row = DispatchAttempt(scope=scope, status="denied" if reason else "reserved", detail={**d, "reason": reason})
        s.add(row)
    if reason:
        raise Denied(f"{reason}. Review permissions and spending in Settings.")
    usage: dict = {}
    status = "interrupted"
    try:
        yield usage
        status = "completed"
    finally:
        with locked(scope) as s:
            saved = s.get(DispatchAttempt, row.id)
            if saved and saved.status == "reserved":
                if all(isinstance(usage.get(k), int) and usage[k] >= 0 for k in ("input", "output")) and usage["input"]:
                    d.update(input=usage["input"], output=usage["output"])
                    if d["billing"] == "metered" and not d["fixed"]:
                        d["cost"] = d["held"] = price(d["input_rate"], d["output_rate"], d["input"], d["output"])
                # Failure or absent usage does not prove a free request. Retain the conservative charge.
                saved.status = status
                saved.detail = d
