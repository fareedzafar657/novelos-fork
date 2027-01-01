"""Local author review. These routes never write to a library or dispatch a model."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field
from sqlalchemy import update
from sqlmodel import Session, col, select

from .. import events
from ..db import get_session
from ..models import Chapter, Project, StoryPolicy, StoryRecord
from ..services import release_review as rr
from ..services import story_evidence as story
from .universes import private

router = APIRouter(tags=["story"], dependencies=[Depends(private)])
ROOT = "/projects/{pid}/story"


class Reference(rr.Strict):
    chapter: str = ""
    revision: int | None = None
    quote: str = ""
    start: int | None = Field(default=None, ge=0)
    research: str = ""
    fact: str = ""


class Change(rr.Strict):
    confirmation: rr.Label
    action: Literal["create", "attach", "remove", "approve", "reject", "settings"]
    reason: rr.Reason
    id: str = ""
    candidate: story.Candidate | None = None
    refs: list[Reference] = Field(default_factory=list, max_length=20)
    index: int | None = Field(default=None, ge=0)
    settings: story.Settings | None = None
    answer: str = ""
    conclusion: story.Conclusion | None = None
    confidence: int | None = Field(default=None, ge=0, le=100)


def choices(research: dict, facts: dict) -> list[dict]:
    options = [{"research": r.id, "label": r.note, "source": r.url, "excerpt": r.excerpt,
                "confidence": round(100 * r.reliability)} for r in research.values()]
    for key, fact in facts.items():
        if not fact["selected"] or fact["override"] or fact["status"] == "fanon":
            continue
        item = next(i for i in fact["accounts"] if i["id"] == fact["selected"])
        options.append({"fact": key, "claim": fact["selected"], "source": item["title"],
                        "label": f"{fact['subject']} · {fact['attribute']} · {fact['value']}",
                        "excerpt": item["position"], "confidence": item["quality"], "status": fact["status"]})
    return sorted(options, key=lambda i: i.get("fact") or i["research"])


@router.get(ROOT)
def board(pid: str, s: Session = Depends(get_session)):
    if not s.get(Project, pid):
        raise HTTPException(404, "Unknown project.")
    prefs = story.settings(s, pid)
    rows = story.records(s, pid)
    states, research, facts = story.assess(s, pid, rows, discover=True)
    options = choices(research, facts)
    chapters = [{"id": key, "revision": revision, "number": number, "title": title}
                for key, revision, number, title in s.exec(select(
                    Chapter.id, Chapter.revision, Chapter.number, Chapter.title
                ).where(Chapter.project_id == pid).order_by(col(Chapter.number)))]
    for item in states.values():
        item["matches"] = []
        if item["origin"] == "private-reference":
            continue
        if item["decision"] != "rejected" and item["conclusion"] in story.BLOCKED:
            terms = {w for w in rr.norm(item["content"]).strip("?.!").split() if len(w) >= 4}
            item["matches"] = [n for n, opt in enumerate(options)
                               if terms.intersection(rr.norm(opt["label"]).strip("?.!").split())]
            if item["matches"]:
                item["state"] = "reassess"
            item["fallback"] = {"ask": "Ask the author before using this.",
                                "abstain": "Leave this unanswered.",
                                "assumption": "Keep any assumption labelled and outside recall."}[prefs.fallback]
    queue = [key for key, i in states.items() if i["state"] not in ("approved", "rejected")]
    result = {"settings": prefs.model_dump(), "items": list(states.values()), "queue": queue,
              "sources": options, "chapters": chapters}
    return {**result, "confirmation": rr.digest([pid, result])}


def reference(s: Session, pid: str, ref: Reference, options: list) -> dict:
    if sum(map(bool, (ref.chapter, ref.research, ref.fact))) != 1:
        raise HTTPException(422, "Choose one supporting source.")
    if ref.chapter:
        ch = s.get(Chapter, ref.chapter, populate_existing=True, with_for_update=True)
        if not ch or ch.project_id != pid or ch.revision != ref.revision or not ref.quote:
            raise HTTPException(409, "Choose a passage from this book's current revision.")
        return story.passage(ch, ref.quote, start=ref.start)
    for item in options:
        if ref.fact and item.get("fact") == ref.fact:
            return {"fact": ref.fact, "claim": item["claim"]}
        if ref.research and item.get("research") == ref.research:
            return story.research_ref(story.sources(s, pid)[ref.research])
    raise HTTPException(409, "This evidence is unavailable.")


def review(row: StoryRecord, change: Change, item: dict, refs: list):
    d = row.data.copy()
    if d["decision"] == "rejected" or (d["origin"] == "codex" and d["decision"] == "pending"):
        raise HTTPException(409, "Rejected ideas stay closed. Review open Codex proposals in the Codex.")
    action = change.action
    if action == "attach" and refs and d["category"] != "idea":
        d["refs"] = d["refs"] + [ref for ref in refs if ref not in d["refs"]]
        if d["decision"] == "approved" and not any(item["checks"]):
            d["decision"] = "pending"
    elif action == "remove" and change.index is not None and change.index < len(d["refs"]):
        d["refs"] = [r for i, r in enumerate(d["refs"]) if i != change.index]
        if not d["refs"]:
            d["decision"] = "pending"
            d["conclusion"] = "unknown"
    elif action == "reject":
        d["decision"] = "rejected"
    elif action == "approve":
        if d["category"] == "idea":
            raise HTTPException(422, "Ideas cannot be promoted to facts.")
        if d["category"] == "ruling":
            d["conclusion"] = "author-defined"
        else:
            if not item["supported"] or item["state"] == "unsupported":
                raise HTTPException(409, "Provide current supporting evidence before approval.")
            if d["category"] == "question":
                if not change.answer:
                    raise HTTPException(422, "Supply the supported answer.")
                d.update(content=change.answer, category="observation")
            elif change.answer:
                d["content"] = change.answer
            d["conclusion"] = change.conclusion or d["conclusion"]
            if d["conclusion"] in story.BLOCKED | {"author-defined"}:
                raise HTTPException(422, "Review the uncertainty before approving this observation.")
        if change.confidence is not None:
            d["confidence"] = change.confidence
        d["decision"] = "approved"
    else:
        raise HTTPException(422, "Check the selected operation.")
    row.data = story.log(d, action, change.reason)


@router.put(ROOT)
def apply(pid: str, change: Change, s: Session = Depends(get_session)):
    s.execute(update(Project).where(col(Project.id) == pid).values(title=Project.title))
    state = board(pid, s)
    if state["confirmation"] != change.confirmation:
        raise HTTPException(409, "Evidence changed. Refresh and review again.")
    refs = [reference(s, pid, r, state["sources"]) for r in change.refs]
    if len({rr.digest(ref) for ref in refs}) != len(refs):
        raise HTTPException(422, "Duplicate support.")
    if change.action == "settings" and change.settings:
        policy = s.get(StoryPolicy, pid) or StoryPolicy(project_id=pid)
        policy.settings = change.settings.model_dump()
        s.add(policy)
    elif change.action == "create" and change.candidate:
        d = change.candidate.model_dump()
        if d["category"] in ("question", "idea"):
            d["conclusion"] = "unknown"
        if d["category"] == "ruling":
            d["conclusion"] = "author-defined"
        elif d["conclusion"] == "author-defined":
            raise HTTPException(422, "Use an author ruling for intentional exceptions.")
        if not refs and d["category"] == "observation" and d["conclusion"] not in story.BLOCKED:
            raise HTTPException(422, "Cite a passage or record an open question.")
        story.stage(s, pid, d, "author", refs, kind="decision" if d["category"] == "ruling" else "fact",
                    approved=False)
    else:
        row = s.get(StoryRecord, change.id, with_for_update=True)
        if not row or row.project_id != pid:
            raise HTTPException(404, "Unknown story assertion.")
        item = next(i for i in state["items"] if i["id"] == row.id)
        review(row, change, item, refs)
        if change.action == "approve" and row.data["conclusion"] == "verified":
            direct = {o["claim"] for o in state["sources"] if o.get("status") == "verified"}
            if not any(ok and not ref.get("context") and ("chapter" in ref or ref.get("claim") in direct)
                       for ref, ok in zip(item["refs"], item["checks"], strict=True)):
                raise HTTPException(422, "Indirect evidence alone cannot verify a fact. Label the inference.")
        story.project_memory(s, row)
        s.add(row)
    s.commit()
    events.publish(pid, "memory.updated", {"story": True})
    return board(pid, s)
