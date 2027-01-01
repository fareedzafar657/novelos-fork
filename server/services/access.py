"""Fail-closed audience checks for opt-in books. The studio session owns its books.

Membership, permissions and story knowledge are independent. Nothing is inferred
from a nullable foreign key, a prompt, a client-supplied role or another book.
"""

from __future__ import annotations

import hashlib
import json
from dataclasses import dataclass
from typing import Literal, cast

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import update
from sqlmodel import Session, col, select

from ..models import Agent, Chapter, CodexEntry, Disclosure, Memory, Message, ProjectAccess, Thread

Resource = Memory | Chapter | Message | CodexEntry
KINDS = {"memory": Memory, "chapter": Chapter, "message": Message, "codex": CodexEntry}
MAX_CONTEXT_BYTES = 24576
PAUSED = "Context paused. The instruction and required material must fit together. Shorten the request or review scope."
REVOKED = "Access changed. Review the current permissions and try again."
UNAVAILABLE = "This operation is unavailable for protected books. Local editing and scoped previews remain available."


class Grant(BaseModel):
    model_config = ConfigDict(extra="forbid")
    audiences: list[str] = Field(min_length=1, max_length=100)
    operations: list[Literal["context", "mcp", "beta"]] = Field(min_length=1, max_length=3)
    known_from: int = Field(default=0, ge=0)
    reveal_at: int = Field(default=0, ge=0)


class Scene(BaseModel):
    model_config = ConfigDict(extra="forbid")
    time: int = Field(ge=0)
    position: int = Field(ge=0)
    viewpoint: str = Field(default="", max_length=100)


@dataclass(frozen=True)
class Scope:
    policy: ProjectAccess
    operation: str
    audiences: frozenset[str]
    time: int
    position: int

    def permits(self, kind: str, row: Resource) -> bool:
        rule = self.policy.rules.get(f"{kind}:{row.id}")
        if not rule or self.operation not in rule["operations"]:
            return False
        if (self.operation == "context" and not any(a.startswith("agent:") for a in self.audiences)
                and any(a.startswith("agent:") for a in rule["audiences"])):
            return False
        if not self.audiences.issubset(rule["audiences"]):
            return False
        if self.time < rule["known_from"] or self.position < rule["reveal_at"]:
            return False
        if isinstance(row, Memory) and (row.valid_from_chapter > self.time or
                (row.valid_to_chapter is not None and self.time >= row.valid_to_chapter)):
            return False
        return rule["stamp"] == stamp(row)


def policy(s: Session, pid: str) -> ProjectAccess | None:
    return s.exec(select(ProjectAccess).where(ProjectAccess.project_id == pid)
                  .execution_options(populate_existing=True)).first()


def legacy_only(s: Session, pid: str) -> None:
    if policy(s, pid):
        raise HTTPException(403, UNAVAILABLE)


def stamp(row: Resource) -> str:
    # Changing approved content invalidates its grant, including changes outside the editor.
    body = row.model_dump(mode="json", exclude={"last_recalled_at", "recall_count", "embedding",
                                               "created_at", "updated_at", "recovery_at", "last_write"})
    return hashlib.sha256(json.dumps(body, sort_keys=True).encode()).hexdigest()


def resource(s: Session, pid: str, kind: str, rid: str) -> Resource:
    if kind not in KINDS:
        raise HTTPException(404, "Record unavailable.")
    row = cast(Resource | None, s.get(KINDS[kind], rid))
    parent = s.get(Thread, row.thread_id) if isinstance(row, Message) else row
    if not row or not parent or parent.project_id != pid:
        raise HTTPException(404, "Record unavailable.")
    return row


def active_agent(s: Session, pid: str, aid: str) -> Agent:
    agent = s.get(Agent, aid, populate_existing=True)
    if not agent or agent.project_id != pid or not agent.enabled:
        raise HTTPException(403, REVOKED)
    return agent


def check_grant(s: Session, pid: str, kind: str, grant: Grant) -> None:
    for who in grant.audiences:
        if who.startswith("agent:"):
            active_agent(s, pid, who[6:])
        elif who.startswith("character:") and who[10:].strip() and len(who) <= 110:
            continue
        elif who not in {"author", "narrator", "reader", "mcp"}:
            raise HTTPException(422, "Unknown audience.")
    if "mcp" in grant.operations and (grant.known_from or grant.reveal_at):
        raise HTTPException(422, "MCP cannot establish a scene boundary. Only timeless records are eligible.")
    if "mcp" in grant.operations and (kind != "memory" or "mcp" not in grant.audiences):
        raise HTTPException(422, "MCP requires an explicit tool audience and a memory.")
    if "beta" in grant.operations and (kind != "chapter" or "reader" not in grant.audiences):
        raise HTTPException(422, "Reader access requires a reviewed chapter.")


def scene_for(p: ProjectAccess, ch: Chapter | None) -> Scene:
    if not ch:
        return Scene(time=0, position=0)
    if ch.id not in p.scenes:
        raise HTTPException(409, "Set the chapter's story time and reading position before previewing it.")
    return Scene.model_validate(p.scenes[ch.id])


def scope_for(s: Session, p: ProjectAccess, agent_id: str | None, chapter: int | None,
              task: str = "draft") -> Scope:
    ch = None
    if chapter is not None:
        ch = s.exec(select(Chapter).where(Chapter.project_id == p.project_id, Chapter.number == chapter)).first()
        if not ch:
            raise HTTPException(404, "Chapter unavailable.")
    scene = scene_for(p, ch)
    audiences = {"author"} if task == "plan" else {"reader", "narrator"}
    if task != "plan" and scene.viewpoint:
        audiences.add("character:" + scene.viewpoint)
    if agent_id:
        active_agent(s, p.project_id, agent_id)
        audiences.add("agent:" + agent_id)
    return Scope(p, "context", frozenset(audiences), scene.time, scene.position)


def memories(s: Session, scope: Scope) -> list[Memory]:
    # Filter before ranking, limits, scoring, embedding and metadata generation.
    rows = s.exec(select(Memory).where(Memory.project_id == scope.policy.project_id)
                  .order_by(col(Memory.pinned).desc(), col(Memory.created_at).desc(), col(Memory.id))).all()
    from .story_evidence import unavailable

    hidden = unavailable(s, scope.policy.project_id)
    return [m for m in rows if m.id not in hidden and scope.permits("memory", m)]


def mandatory(m: Memory) -> bool:
    return m.pinned or m.kind in ("decision", "preference")


def lock(s: Session, p: ProjectAccess, revision: int, *, advance: bool = False) -> None:
    result = s.execute(update(ProjectAccess).where(col(ProjectAccess.id) == p.id,
                       col(ProjectAccess.revision) == revision).values(revision=revision + int(advance))
                       .execution_options(synchronize_session=False))
    if result.rowcount != 1:  # type: ignore[attr-defined]
        raise HTTPException(409, REVOKED)
    s.refresh(p)


def record(s: Session, p: ProjectAccess, operation: str, recipient: str, resources: list[str]) -> None:
    s.add(Disclosure(project_id=p.project_id, revision=p.revision, operation=operation,
                     recipient=recipient, resources=resources))


def retire(s: Session, pid: str, aid: str) -> None:
    p = policy(s, pid)
    if not p:
        return
    lock(s, p, p.revision, advance=True)
    who = "agent:" + aid
    # Never broaden the remaining audience on retirement. A grant tied to this
    # principal must be explicitly reviewed again, even if the FK becomes NULL.
    p.rules = {k: rule for k, rule in p.rules.items() if who not in rule["audiences"]}
    record(s, p, "retire", who, [])


def budget(*parts: str) -> None:
    if sum(len(part.encode()) for part in parts) > MAX_CONTEXT_BYTES:
        raise HTTPException(409, PAUSED)


def protected_context(s: Session, scope: Scope, task: str, chapter: int | None, query: str,
                      role: str, thread_id: str | None = None):
    """Assemble only reviewed fields. Free-form transcript and custom prompts are never inherited."""
    from ..agents.context import ContextPack, role_prompt
    from ..agents.memory import score_memories

    pid = scope.policy.project_id
    allowed = memories(s, scope)
    rules = [m for m in allowed if mandatory(m)]
    system = role_prompt(role, with_contract=task != "chat")
    if rules:
        system += "\n\n## Author rulings (binding)\n" + "\n".join("- " + m.content for m in rules)
    user = f"Task: {task}\nAuthor instruction: {query}"
    budget(system, user)
    used = ["memory:" + m.id for m in rules]
    picked: list[Memory] = []
    names: list[str] = []

    def include(kind: str, row: Resource, text: str) -> bool:
        nonlocal user
        if not scope.permits(kind, row):
            return False
        extra = "\n\n" + text
        if len((system + user + extra).encode()) > MAX_CONTEXT_BYTES:
            return False
        user += extra
        used.append(kind + ":" + row.id)
        return True

    if chapter is not None:
        for ch in s.exec(select(Chapter).where(Chapter.project_id == pid,
                         col(Chapter.number).in_([chapter, chapter - 1])).order_by(col(Chapter.number).desc())):
            if ch.number == chapter:
                include("chapter", ch, "Current chapter\n" + ch.text)
            else:
                include("chapter", ch, "Previous chapter\n" + ch.text[-1600:])
    if thread_id:
        thread = s.get(Thread, thread_id)
        if not thread or thread.project_id != pid:
            raise HTTPException(404, "Thread unavailable.")
        messages = s.exec(select(Message).where(Message.thread_id == thread_id, Message.intent != "unverified")
                          .order_by(col(Message.created_at))).all()
        for msg in [m for m in messages if scope.permits("message", m)][-12:]:
            include("message", msg, "Conversation\n" + msg.body)
    optional = [m for m in allowed if not mandatory(m)]
    for _, m in score_memories(optional, query, scope.time)[:12]:
        if include("memory", m, m.content):
            picked.append(m)
    for entry in s.exec(select(CodexEntry).where(CodexEntry.project_id == pid)):
        if len(names) >= 12:
            break
        if scope.permits("codex", entry) and entry.name.lower() in user.lower() and include(
                "codex", entry, entry.name + " · " + entry.summary):
            names.append(entry.name)
    return ContextPack(system, user, picked, names, used, scope.policy.revision)
