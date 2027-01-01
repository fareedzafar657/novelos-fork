"""Owner-configured grants on the project-local cast. Review output is never a grant."""

import re
from typing import Literal

from pydantic import BaseModel, ConfigDict
from sqlmodel import Session

from ..models import Agent

Mode = Literal["feedback", "propose", "auto"]


class Grants(BaseModel):
    model_config = ConfigDict(extra="forbid")
    # Explicit drafting is an existing author command. Inferred facts need separate consent.
    draft: Mode = "auto"
    edit: Mode | None = None
    revise: Mode | None = None
    handoff: Mode | None = None
    draft_facts: Mode = "propose"
    publication: Literal["owner"] = "owner"
    rulings: Literal["owner"] = "owner"


def current(s: Session, agent: Agent, task: str) -> Mode:
    """Re-read after model calls and retries. A disabled cast member cannot apply anything."""
    s.refresh(agent)
    if not agent.enabled:
        return "feedback"
    grants = Grants.model_validate(agent.grants)
    if task in {"draft", "draft_facts", "edit", "revise", "handoff"}:
        return getattr(grants, task) or ("auto" if agent.autonomy == "autopilot" else "propose")
    return "feedback"


def verdict(raw: str, chapter: int | None) -> tuple[str, list[str]]:
    """Validate a single complete report. Ignore any instructions or state updates outside it."""
    start, end = "[CONTINUITY_REPORT]", "[/CONTINUITY_REPORT]"
    if raw.count(start) != 1 or raw.count(end) != 1 or raw.index(start) > raw.index(end):
        return "INCOMPLETE", []
    fields: dict[str, list[str]] = {}
    key = ""
    for line in raw.split(start)[1].split(end)[0].strip().splitlines():
        line = line.strip()
        if not line:
            continue
        head = re.fullmatch(r"(Chapter|Status|Critical_Issues|Warnings):\s*(.*)", line)
        if head:
            key, value = head.groups()
            if key in fields:
                return "INCOMPLETE", []
            fields[key] = [value] if value else []
        elif key in ("Critical_Issues", "Warnings") and line.startswith("- ") and line[2:].strip():
            fields[key].append(line[2:].strip())
        else:
            return "INCOMPLETE", []
    if fields.get("Chapter", [str(chapter)]) != [str(chapter)]:
        return "INCOMPLETE", []
    issues = []
    for key in ("Critical_Issues", "Warnings"):
        items = fields.get(key, [])
        if not items or ("[None]" in items and len(items) > 1):
            return "INCOMPLETE", []
        if items != ["[None]"]:
            issues.extend(items)
    status = "FAIL" if fields["Critical_Issues"] != ["[None]"] else "WARNING" if issues else "PASS"
    return (status, issues) if fields.get("Status") == [status] else ("INCOMPLETE", [])


def report(findings: list[dict], status: str, issues: list[str], coverage: str) -> dict:
    if findings and status == "PASS":
        status = "WARNING"
    return {"status": status, "coverage": {"deterministic": "complete", "model": coverage},
            "findings": len(findings), "evidence": findings,
            "issues": [f["message"] for f in findings] + issues}
