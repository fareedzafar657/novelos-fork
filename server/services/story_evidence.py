"""Project-only evidence. Resolve support again before any ranked or binding recall."""

from typing import Literal

from fastapi import HTTPException
from pydantic import Field
from sqlmodel import Session, col, select

from ..models import (
    Chapter,
    Memory,
    ResearchSource,
    ResearchTask,
    StoryPolicy,
    StoryRecord,
    UniverseMembership,
    UniverseRelease,
)
from ..models.base import now
from . import release_review as rr

Conclusion = Literal["verified", "inferred", "estimated", "disputed", "unknown", "author-defined"]
Category = Literal["observation", "idea", "question", "ruling"]
BLOCKED = {"unknown", "disputed"}


class Settings(rr.Strict):
    automatic: list[Literal["draft", "import", "research", "reflection", "passage"]] = Field(
        default=["draft", "import", "research", "reflection"])
    watch: list[rr.Label] = Field(default_factory=list, max_length=16)
    fallback: Literal["ask", "abstain", "assumption"] = "ask"


class Candidate(rr.Strict):
    content: rr.Reason
    branch: rr.Label = "main"
    perspective: rr.Label = "narrator"
    time: int = Field(default=0, ge=0)
    category: Category = "observation"
    conclusion: Conclusion = "verified"
    confidence: int = Field(default=0, ge=0, le=100)
    explanation: rr.Reason


def settings(s: Session, pid: str) -> Settings:
    row = s.get(StoryPolicy, pid)
    return Settings(**row.settings) if row else Settings()


def records(s: Session, pid: str) -> list[StoryRecord]:
    return list(s.exec(select(StoryRecord).where(StoryRecord.project_id == pid).order_by(StoryRecord.id)))


def passage(ch: Chapter, quote: str = "", *, start: int | None = None, end: int | None = None) -> dict:
    from .retention import BREAK

    if quote:
        if start is None and ch.text.count(quote) != 1:
            raise HTTPException(409, "Select one exact passage in the saved chapter.")
        start = ch.text.index(quote) if start is None else start
        end = start + len(quote)
        if start < 0 or ch.text[start:end] != quote:
            raise HTTPException(409, "Passage changed. Review the saved chapter.")
    start = start or 0
    end = len(ch.text) if end is None else end
    text = ch.text[start:end]
    if not text.strip():
        raise HTTPException(422, "Choose a nonempty passage.")
    return {"chapter": ch.id, "number": ch.number, "revision": ch.revision,
            "scene": 1 + len(BREAK.findall(ch.text[:start])), "start": start, "end": end,
            "hash": rr.digest(text), "quote": quote, "whole": start == 0 and end == len(ch.text) and not quote}


def library(s: Session, pid: str) -> dict:
    link = s.exec(select(UniverseMembership).where(UniverseMembership.project_id == pid)).first()
    release = s.get(UniverseRelease, link.release_id) if link else None
    if not release:
        return {}
    uid = release.universe_id
    rows = rr.live(s, rr.originals(s, uid))
    prefs = rr.preferences(s, pid, uid)
    return rr.book_facts(s, rows, release.id, prefs)


def sources(s: Session, pid: str) -> dict[str, ResearchSource]:
    return {r.id: r for r in s.exec(select(ResearchSource).join(ResearchTask).where(
        ResearchTask.project_id == pid, ResearchTask.status == "done"))}


def supported(ref: dict, chapters: dict, research: dict, facts: dict) -> bool:
    if "withdrawn" in ref:
        return False
    if "research" in ref:
        r = research.get(ref["research"])
        return bool(r and rr.digest([r.url, r.excerpt, r.note]) == ref["hash"])
    if "fact" in ref:
        f = facts.get(ref["fact"])
        return bool(f and f["selected"] == ref["claim"] and not f["override"])
    ch = chapters.get(ref["chapter"])
    if not ch or ch.number != ref["number"]:
        return False
    if ref["whole"]:
        return rr.digest(ch.text) == ref["hash"]
    if ref["quote"] and ch.revision != ref["revision"]:
        # A unique unchanged span can move when surrounding prose changes.
        from .retention import BREAK

        return (ch.text.count(ref["quote"]) == 1
                and 1 + len(BREAK.findall(ch.text[:ch.text.index(ref["quote"])])) == ref["scene"])
    return rr.digest(ch.text[ref["start"]:ref["end"]]) == ref["hash"]


def assess(s: Session, pid: str, rows: list[StoryRecord], *, discover: bool = False) -> tuple:
    refs = [ref for row in rows for ref in row.data["refs"]]
    ids = {ref["chapter"] for ref in refs if "chapter" in ref}
    chapters = {c.id: c for c in s.exec(select(Chapter).where(
        Chapter.project_id == pid, col(Chapter.id).in_(ids)))} if ids else {}
    research = sources(s, pid) if discover or any("research" in ref for ref in refs) else {}
    facts = library(s, pid) if discover or any("fact" in ref for ref in refs) else {}
    states = {}
    for row in rows:
        d = row.data
        checks = [supported(ref, chapters, research, facts) for ref in d["refs"]]
        support = [ok for ref, ok in zip(d["refs"], checks, strict=True) if not ref.get("context")]
        lost = bool(support and not any(support))
        state = d["decision"]
        if state != "rejected":
            if lost:
                state = "unsupported"
            elif d["conclusion"] in BLOCKED:
                state = "reassess" if any(support) else d["conclusion"]
            elif not all(checks):
                state = "partial"
        states[row.id] = {**d, "id": row.id, "memory": row.memory_id, "state": state, "checks": checks,
                          "supported": any(support)}
    # Reflections depend on every fact supplied to the model as well as their own passage.
    by_memory = {r.memory_id: states[r.id] for r in rows if r.memory_id}
    for item in states.values():
        if item["decision"] != "rejected" and any(
            mid not in by_memory or by_memory[mid]["state"] not in ("approved", "partial")
            or by_memory[mid]["decision"] != "approved" for mid in item["depends"]
        ):
            item["state"] = "unsupported"
    return states, research, facts


def unavailable(s: Session, pid: str, time: int | None = None) -> set[str]:
    rows = records(s, pid)
    if not rows:
        return set()
    states, _, _ = assess(s, pid, rows)
    return {r.memory_id for r in rows if r.memory_id and
            (states[r.id]["state"] not in ("approved", "partial") or r.data["decision"] != "approved"
             or (time is not None and r.data["time"] > time) or r.data["branch"] != "main" or r.data["perspective"] != "narrator")}


def log(data: dict, action: str, reason: str) -> dict:
    change = {"action": action, "reason": reason, "at": now().isoformat(),
              "conclusion": data["conclusion"], "content": data["content"],
              "confidence": data["confidence"], "refs": data["refs"]}
    return {**data, "history": [*data.get("history", []), change]}


def project_memory(s: Session, row: StoryRecord) -> Memory | None:
    d = row.data
    if (d["decision"] != "approved" or d["category"] == "idea" or d["conclusion"] in BLOCKED
            or d["branch"] != "main" or d["perspective"] != "narrator"):
        return None
    m = s.get(Memory, row.memory_id) if row.memory_id else None
    if not m:
        m = Memory(project_id=row.project_id, kind=d["kind"], chapter=d["time"] or None,
                   valid_from_chapter=d["time"], source=d["source"], importance=d["importance"])
    confidence = f", {d['confidence']}%" if d["confidence"] else ""
    prefix = f"[{d['conclusion']}{confidence}] " if d["conclusion"] in ("inferred", "estimated") else ""
    m.content = prefix + d["content"]
    m.embedding = None
    s.add(m)
    s.flush()
    row.memory_id = m.id
    return m


def stage(s: Session, pid: str, data: dict, origin: str, refs: list, *, source: str = "story",
          kind: str = "fact", importance: float = 0.6, approved: bool | None = None,
          depends: list | None = None) -> StoryRecord:
    auto = origin in settings(s, pid).automatic if approved is None else approved
    if not refs or data["category"] in ("idea", "question") or data["conclusion"] in BLOCKED:
        auto = False
    if auto and any(r.data["decision"] == "rejected" and r.data["branch"] == data["branch"]
                    and rr.norm(r.data["content"]) == rr.norm(data["content"]) for r in records(s, pid)):
        auto = False
    decision = "approved" if auto else "pending"
    payload = {**data, "refs": refs, "depends": depends or [], "decision": decision, "kind": kind,
               "source": source, "origin": origin, "importance": importance}
    row = StoryRecord(project_id=pid, data=log(payload, decision, data["explanation"]))
    project_memory(s, row)
    s.add(row)
    return row


def capture(s: Session, pid: str, content: str, origin: str, source: str, chapter: int | None,
            refs: list, *, kind: str = "fact", importance: float = 0.6, approved: bool | None = None,
            depends: list | None = None) -> StoryRecord:
    inferred = kind in ("research", "reflection")
    question = content.rstrip().endswith(("?", "？"))
    data = {"content": content, "branch": "main", "perspective": "narrator", "time": chapter or 0,
            "category": "observation", "conclusion": "inferred" if inferred else "verified",
            "confidence": round(importance * 100) if kind == "research" else 0,
            "explanation": f"{origin} · {source}"}
    if question:
        refs = [{**r, "context": True} for r in refs]
        data.update(category="question", conclusion="unknown", confidence=0)
    return stage(s, pid, data, origin, refs, source=source, kind=kind, importance=importance,
                 approved=approved, depends=depends)


def scan(s: Session, ch: Chapter):
    """Optional literal line extraction. No provider call during saves."""
    rows = records(s, ch.project_id)
    for row in rows:
        if row.data["decision"] == "rejected":
            continue
        refs = row.data["refs"]
        changed = [{**r, "withdrawn": ch.revision}
                   if r.get("chapter") == ch.id and "withdrawn" not in r
                   and not supported(r, {ch.id: ch}, {}, {}) else r for r in refs]
        if changed != refs:
            row.data = log({**row.data, "refs": changed}, "withdraw", f"Chapter {ch.number} revised")
            s.add(row)
    watch = settings(s, ch.project_id).watch
    if not watch:
        return
    old = {r.data["content"] for r in rows if r.data["origin"] == "passage"
           and r.data["refs"][0]["chapter"] == ch.id}
    offset = 0
    for line in ch.text.splitlines(keepends=True):
        text = line.strip()
        if text and len(text) <= 600 and text not in old and any(rr.norm(w) in rr.norm(text) for w in watch):
            ref = passage(ch, text, start=offset + line.index(text))
            capture(s, ch.project_id, text, "passage", f"chapter:{ch.number}", ch.number, [ref])
            old.add(text)
        offset += len(line)


def research_ref(item: ResearchSource) -> dict:
    return {"research": item.id, "hash": rr.digest([item.url, item.excerpt, item.note])}


def extracted(ch: Chapter, content: str, *, end: int | None = None) -> dict:
    """Never invent an exact quote when the extractor paraphrases its input."""
    end = min(len(ch.text), end) if end is not None else len(ch.text)
    if ch.text.count(content) == 1 and content in ch.text[:end]:
        return passage(ch, content)
    return passage(ch, end=end)


def codex_text(x) -> str:
    return f"{x.name} ({x.kind})" + (f": {x.summary}" if x.summary else "")


def codex_decision(s: Session, x, entry: str | None):
    pid = x.project_id
    rows = records(s, pid)
    row = next((r for r in rows if r.data["source"] == "proposal:" + x.id), None)
    if not row:
        # Proposals created before evidence tracking have no certified passage.
        row = capture(s, pid, codex_text(x), "codex", "proposal:" + x.id, x.first_chapter, [], approved=False)
    if entry and row.data["refs"] and assess(s, pid, [row])[0][row.id]["state"] == "unsupported":
        raise HTTPException(409, "The proposal's supporting passage changed. Review it again.")
    if entry and any(r.data["decision"] == "rejected" and r.data["branch"] == "main"
                     and rr.norm(r.data["content"]) in {rr.norm(x.name), rr.norm(x.summary), rr.norm(codex_text(x))}
                     for r in rows):
        raise HTTPException(409, "This idea was rejected in story review.")
    action = "approved" if entry else "rejected"
    source = f"codex:{entry}" if entry else row.data["source"]
    row.data = log({**row.data, "source": source, "decision": action,
                    "conclusion": "verified" if row.data["refs"] else "author-defined"}, action, "Codex review")
    project_memory(s, row)
    s.add(row)
