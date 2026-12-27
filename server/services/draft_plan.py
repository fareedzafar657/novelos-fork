"""Versioned Director outlines. The only prose write is the existing guarded preview acceptance."""

import hashlib
import json
import secrets
from copy import deepcopy
from typing import Literal

from fastapi import HTTPException
from pydantic import Field
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from ..agents import outline
from ..models import Chapter, CodexEntry, DirectorPlan
from . import chronology, continuity, review_policy
from . import writing_modes as wm


class Unit(wm.Strict):
    id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,48}$")
    text: str = Field(min_length=1, max_length=1200)
    words: int = Field(ge=10, le=2000)
    requires: list[str] = Field(default_factory=list, max_length=32)
    checkpoint: bool = False
    entity: str = Field(default="", max_length=100)
    fact: str = Field(default="", max_length=100)
    expected: str = Field(default="", max_length=160)


class Outline(wm.Strict):
    title: str = Field(min_length=1, max_length=100)
    depth: Literal["scene", "beat", "detailed"] = "beat"
    constraints: str = Field(default="", max_length=1200)
    warnings: Literal["flag", "pause"] = "pause"
    minor_spacing: bool = False
    units: list[Unit] = Field(min_length=1, max_length=48)


class Request(wm.Strict):
    action: Literal["read", "save", "approve", "draft", "reset", "regenerate"]
    chapter_id: str
    revision: int = Field(ge=0)
    serial: int = Field(default=0, ge=0)
    plan: Outline | None = None
    exception: str = Field(default="", max_length=500)
    evidence: str = ""
    protected: wm.Span | None = None
    unit: Unit | None = None


def require(ok, message: str):
    if not ok:
        raise HTTPException(409, message)


def store(s: Session, ch: Chapter, serial: int, state: dict):
    if serial:
        result = s.execute(
            update(DirectorPlan)
            .where(col(DirectorPlan.chapter_id) == ch.id, col(DirectorPlan.serial) == serial)
            .values(state=state, serial=serial + 1)
            .execution_options(synchronize_session=False)
        )
        require(result.rowcount == 1, "Plan changed. Reload the plan.")  # type: ignore[attr-defined]
    else:
        s.add(DirectorPlan(chapter_id=ch.id, serial=1, state=state))
        try:
            s.flush()
        except IntegrityError:
            raise HTTPException(409, "Another tab saved a plan. Reload it.") from None


def findings(s: Session, ch: Chapter, state: dict) -> list[dict]:
    plan = state["history"][-1]
    done = state["done"]
    issues: list[dict] = []
    seen = {unit["id"] for unit in plan["units"][:done]}
    for index, unit in enumerate(plan["units"][done:], done):
        issues.extend(
            {
                "index": index,
                "severity": "critical",
                "confidence": "high",
                "blocking": True,
                "message": f"Missing earlier prerequisite {key}. Move it first or revise this beat.",
            }
            for key in unit["requires"]
            if key not in seen
        )
        seen.add(unit["id"])
        if unit["entity"]:
            entries = s.exec(
                select(CodexEntry).where(CodexEntry.project_id == ch.project_id, CodexEntry.name == unit["entity"])
            ).all()
            actual = entries[0].facts.get(unit["fact"]) if len(entries) == 1 else None
            if actual is None or str(actual) != unit["expected"]:
                value = "unverified" if actual is None else str(actual)[:160]
                issues.append(
                    {
                        "index": index,
                        "severity": "critical",
                        "blocking": True,
                        "confidence": "unknown" if actual is None else "high",
                        "message": f"{unit['entity']} · {unit['fact']} expects {unit['expected']}, "
                        f"found {value}. Revise the beat or explain an intentional exception.",
                    }
                )
    if done < len(plan["units"]):
        checks = continuity.continuity_findings(s, ch.project_id, ch.number, persist=False)
        for f in checks + chronology.director_checks(s, ch):
            severity = f["severity"]
            confidence = "high" if f.get("spans") or severity == "critical" else "review"
            blocking = severity == "critical" or (
                severity == "warning" and (confidence == "high" or plan["warnings"] == "pause")
            )
            issues.append(
                {
                    "index": done,
                    "severity": severity,
                    "confidence": confidence,
                    "blocking": blocking,
                    "key": f["key"],
                    "message": f["message"],
                    "spans": f.get("spans", []),
                }
            )
    return issues


def evidence(state: dict, issues: list[dict]) -> str:
    relevant = [i for i in issues if i["blocking"] and i["index"] == state["done"]]
    if not relevant:
        return ""
    return hashlib.sha256(json.dumps(relevant, sort_keys=True).encode()).hexdigest()


def review(s: Session, ch: Chapter, serial: int, state: dict) -> dict:
    issues = findings(s, ch, state)
    return {
        **state,
        "serial": serial,
        "issues": issues,
        "evidence": evidence(state, issues),
        "stale": state["base"] != ch.revision,
    }


def check(s: Session, ch: Chapter, state: dict):
    require(state["base"] == ch.revision, "Manuscript changed. Save and review a new version.")
    require(state["through"] > state["done"], "Approve this checkpoint first.")
    fingerprint = evidence(state, findings(s, ch, state))
    require(fingerprint == state["allowed"], "Conflict detected. Review this unit again.")


def verify(s: Session, ch: Chapter, key: str, agent_id: str, *, finish: bool = False):
    row = s.get(DirectorPlan, ch.id, with_for_update=finish, populate_existing=True)
    if not row or row.state["pending"] != key:
        raise HTTPException(409, "Director review was closed or replaced.")
    state = deepcopy(row.state)
    require(state["approvals"][-1]["agent"] == agent_id, "Assigned agent changed. Approve again.")
    check(s, ch, state)
    if finish:
        state.update(done=state["done"] + 1, base=ch.revision + 1, pending="", allowed="")
        store(s, ch, row.serial, state)


def execute(s: Session, pid: str, n: int, body: Request) -> dict:
    ch, agent = wm.authorize(s, pid, n, wm.Transition(mode="director", chapter_id=body.chapter_id))
    if agent is None:
        raise HTTPException(403, "No Director agent is available.")
    require(ch.revision == body.revision, "Chapter changed. Refresh it before reviewing.")
    row = s.get(DirectorPlan, ch.id)
    serial = row.serial if row else 0
    state = (
        deepcopy(row.state)
        if row
        else {
            "history": [],
            "done": 0,
            "through": 0,
            "base": ch.revision,
            "pending": "",
            "allowed": "",
            "approvals": [],
        }
    )
    if body.action == "read":
        if row:
            return review(s, ch, serial, state)
        items = outline.budgeted_beats(ch.beats, ch.target_words)
        seed = [
            Unit(id=f"b{i}", text=item["text"][:1200], words=min(2000, item["words"]))
            for i, item in enumerate(items[:48], 1)
        ]
        return {**state, "serial": 0, "seed": seed, "issues": [], "evidence": "", "stale": False}
    require(body.serial == serial, "Plan changed. Reload before continuing.")
    done = state["done"]
    if body.action == "reset":
        key = state["pending"]
        require(key, "No active proposal.")
        state["pending"] = ""
        store(s, ch, serial, state)
        s.commit()
        try:
            wm.discard(pid, n, wm.Ticket(key=key))
        except HTTPException as exc:
            if exc.status_code != 404:
                raise
        return {"closed": True}
    require(not state["pending"], "Finish or discard the active preview first.")
    if body.action == "regenerate":
        if not body.unit:
            raise HTTPException(422, "Choose one unit.")
        return wm.start(
            s,
            pid,
            n,
            command(
                ch,
                body,
                body.unit,
                "Suggest one alternative outline beat. "
                "Keep the intended outcome. Return only a short beat summary, no drafted prose.",
            ),
            outline_only=True,
        )
    if body.action == "save" and body.plan:
        units = body.plan.units
        require(len({u.id for u in units}) == len(units), "Beat IDs must be unique.")
        for unit in units:
            require(
                unit.text.strip()
                and (
                    all((unit.entity.strip(), unit.fact.strip(), unit.expected.strip()))
                    or not any((unit.entity, unit.fact, unit.expected))
                ),
                "Complete each beat and its Codex condition.",
            )
        plan = body.plan.model_dump()
        if done:
            require(
                plan["units"][:done] == state["history"][-1]["units"][:done],
                "Accepted units are fixed. Replan only the remainder.",
            )
        state["history"].append({**plan, "revision": ch.revision})
        state.update(base=ch.revision, through=done, allowed="")
    elif row and body.action == "approve":
        require(state["base"] == ch.revision, "Save a new version against this manuscript.")
        current = state["history"][-1]["units"]
        require(done < len(current), "All units are complete.")
        fingerprint = evidence(state, findings(s, ch, state))
        require(
            not fingerprint or (body.exception.strip() and fingerprint == body.evidence),
            "Resolve the conflict or explain an exception for these exact findings.",
        )
        through = next((i for i in range(done + 1, len(current)) if current[i]["checkpoint"]), len(current))
        state.update(through=through, allowed=fingerprint)
        state["approvals"].append(
            {
                "agent": agent.id,
                "version": len(state["history"]),
                "revision": ch.revision,
                "start": done,
                "through": through,
                "exception": body.exception if fingerprint else "",
                "evidence": fingerprint,
            }
        )
    elif row and body.action == "draft":
        check(s, ch, state)
        require(state["approvals"][-1]["agent"] == agent.id, "Assigned agent changed. Approve again.")
        active = state["history"][-1]
        unit = Unit.model_validate(active["units"][done])
        spec = outline.beat_spec(done, len(active["units"]), unit.model_dump())
        guidance = {
            "scene": "Write a complete scene with a clear turn.",
            "beat": "Draft only the next action and its immediate effect.",
            "detailed": "Show motivation, emotional change and consequences in this beat.",
        }
        direction = (
            f"Use this approved alternative instead of older chapter beats. {guidance[active['depth']]} "
            f"{spec}\nConstraints: {active['constraints']}"
        )
        if unit.entity:
            direction += f"\nPlanned condition: {unit.entity} / {unit.fact} = {unit.expected}."
        if state["allowed"]:
            direction += "\nIntentional deviation for this unit only: " + state["approvals"][-1]["exception"]
        cmd = command(ch, body, unit, direction)
        key = secrets.token_urlsafe(32)
        state["pending"] = key
        store(s, ch, serial, state)
        # Reserve one generation before dispatch. A failed or interrupted job needs explicit reset.
        s.commit()
        spacing = active["minor_spacing"] and review_policy.current(s, agent, "draft") == "auto"
        return wm.start(s, pid, n, cmd, director_key=key, spacing=bool(spacing))
    else:
        raise HTTPException(422, "Save an outline before reviewing it.")
    store(s, ch, serial, state)
    response = review(s, ch, serial + 1, state)
    s.commit()
    return response


def command(ch: Chapter, body: Request, unit: Unit, direction: str) -> wm.Command:
    end = len(ch.text)
    return wm.Command(
        mode="director",
        chapter_id=ch.id,
        revision=ch.revision,
        scope="cursor",
        target=wm.Span(start=end, end=end),
        protected=body.protected,
        words=100 if body.action == "regenerate" else unit.words,
        instruction=direction + ("\n" + unit.text if body.action == "regenerate" else ""),
    )
