"""Private reading annotations. Only a separately confirmed author idea crosses into Story Review."""

import re
from collections import Counter
from typing import Annotated, Literal

from fastapi import HTTPException
from pydantic import Field
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col

from ..models import ReadingShelf, SourceReceipt, StoryRecord
from ..models.base import new_id
from . import release_review as rr
from . import source_inventory, story_evidence

Chapter = Annotated[int, Field(ge=1, le=1000000)]
Tag = Annotated[str, Field(min_length=1, max_length=48)]
ORIGIN = "private-reference"


class Note(rr.Strict):
    chapter: Chapter
    locator: rr.Label
    kind: Literal["bookmark", "observation", "interpretation", "question"]
    text: str = ""
    tags: list[Tag] = Field(default_factory=list, max_length=12)


class Idea(rr.Strict):
    content: Annotated[str, Field(min_length=10, max_length=280)]
    branch: rr.Label
    time: int = Field(ge=0, le=1000000)


class Permissions(rr.Strict):
    cutoff: Chapter
    analysis: bool
    transfer: bool


class Request(rr.Strict):
    action: Literal["open", "search", "analyze", "settings", "save", "delete", "preview", "transfer", "withdraw"]
    revision: int = Field(default=0, ge=0)
    query: str = ""
    id: str = ""
    permissions: Permissions | None = None
    note: Note | None = None
    idea: Idea | None = None
    confirmation: str = ""


def reading(item: SourceReceipt) -> bool:
    return (item.scope.startswith("book/") and item.details["destination"] == "reading"
            and item.details["family"] == "fanfiction")


def works(s: Session, scope: str) -> list[dict]:
    return [{"id": item.id, "title": item.details["title"], "edition": item.details["edition"],
             "revision": item.details["revision"]} for item in source_inventory.inventory(s, scope) if reading(item)]


def visible(shelf: ReadingShelf, query: str = "") -> list[dict]:
    terms = rr.norm(query).split()
    result = []
    for n in shelf.notes:
        if n["chapter"] > shelf.cutoff:
            continue
        haystack = rr.norm(" ".join([n["text"], n["kind"], n["locator"], *n["tags"]]))
        if all(term in haystack for term in terms):
            result.append(n)
    return sorted(result, key=lambda n: n["chapter"])


def view(shelf: ReadingShelf, query: str = "", analyze: bool = False) -> dict:
    notes = visible(shelf, query)
    result: dict = {"revision": shelf.revision, "cutoff": shelf.cutoff, "analysis": shelf.analysis,
                    "transfer": shelf.transfer, "notes": notes}
    if analyze:
        if not shelf.analysis:
            raise HTTPException(403, "Enable local note analysis for this work first.")
        tags = Counter(tag for n in notes for tag in sorted({rr.norm(t) for t in n["tags"]}))
        result["summary"] = {"counts": dict(Counter(n["kind"] for n in notes)),
                             "chapters": sorted({n["chapter"] for n in notes}),
                             "tags": tags.most_common(12)}
    return result


def withdraw(s: Session, receipt: SourceReceipt, note: dict) -> None:
    key = note.pop("proposal", None)
    if not key:
        return
    row = s.get(StoryRecord, key, with_for_update=True)
    if (row and row.project_id == receipt.scope[5:] and row.data["origin"] == ORIGIN
            and row.data["source"] == f"reading:{receipt.id}:{note['id']}"):
        s.delete(row)


def forget(s: Session, receipt: SourceReceipt) -> None:
    shelf = s.get(ReadingShelf, receipt.id, with_for_update=True)
    if shelf:
        for n in shelf.notes:
            withdraw(s, receipt, dict(n))


def copied(content: str, notes: list[dict], item: SourceReceipt) -> bool:
    """Reject direct reuse of stored annotations. Never open a file to inspect a proposed idea."""
    def clean(text):
        return " ".join(re.findall(r"\w+", rr.norm(text)))

    idea = clean(content)
    words = idea.split()
    if not idea or re.search(r"(?i)\bhandoff\s+@", content):
        return True
    material = [item.details[k] for k in ("title", "creator", "locator")]
    for n in notes:
        material.extend([n["text"], n["locator"], *n["tags"]])
    for text in material:
        original = clean(text)
        if not original:
            continue
        if idea in original or (len(original) >= 8 and original in idea):
            return True
        if any(len(word) >= 10 and word in original.split() for word in words):
            return True
        if any(" ".join(words[i:i + 4]) in original for i in range(len(words) - 3)):
            return True
        if any(idea[i:i + 16] in original for i in range(len(idea) - 15)):
            return True
    return False


def promotion(s: Session, item: SourceReceipt, shelf: ReadingShelf, n: dict, body: Request) -> dict | None:
    if not shelf.transfer:
        raise HTTPException(403, "Idea transfer is disabled.")
    idea = body.idea
    allowed = visible(shelf)
    if (not idea or n.get("proposal") or copied(idea.content, allowed, item)
            or copied(idea.content + " " + idea.branch, allowed, item)):
        raise HTTPException(422, "Use a new abstract idea in your own words, with no copied passages.")
    token = rr.digest([item.scope, item.id, item.fingerprint, shelf.revision, n["id"], idea.model_dump()])
    if body.action == "preview":
        return {"confirmation": token, "idea": idea.model_dump(), "book": item.scope[5:]}
    if body.confirmation != token:
        raise HTTPException(409, "Preview the exact proposal and destination again.")
    candidate = story_evidence.Candidate(**idea.model_dump(), category="idea", conclusion="unknown",
                                         explanation="Author adaptation from private reading. Not evidence.")
    row = story_evidence.stage(s, item.scope[5:], candidate.model_dump(), ORIGIN, [],
                               source=f"reading:{item.id}:{n['id']}", approved=False)
    n["proposal"] = row.id
    return None


def handle(s: Session, scope: str, key: str, body: Request) -> dict:
    item = source_inventory.find(s, scope, key)
    if not reading(item):
        raise HTTPException(404, "Unknown private work.")
    shelf = s.get(ReadingShelf, key, with_for_update=True) or ReadingShelf(
        receipt_id=key, revision=0, cutoff=1, analysis=False, transfer=False, notes=[])
    if body.action == "open":
        return view(shelf)
    if body.revision != shelf.revision:
        raise HTTPException(409, "This reading shelf changed. Reopen the work.")
    if body.action in ("search", "analyze"):
        return view(shelf, body.query, body.action == "analyze")

    notes = [dict(n) for n in shelf.notes]
    current = next((n for n in notes if n["id"] == body.id and n["chapter"] <= shelf.cutoff), None)
    if body.action == "settings" and body.permissions:
        prefs = body.permissions
        for n in notes:
            if not prefs.transfer or n["chapter"] > prefs.cutoff:
                withdraw(s, item, n)
        shelf.cutoff, shelf.analysis, shelf.transfer = prefs.cutoff, prefs.analysis, prefs.transfer
    elif body.action == "save" and body.note:
        note = body.note
        if note.chapter > shelf.cutoff or (body.id and not current):
            raise HTTPException(422, "Choose a visible chapter and note.")
        if note.kind != "bookmark" and not note.text:
            raise HTTPException(422, "Enter a reading note.")
        if current:
            withdraw(s, item, current)
            notes.remove(current)
        if len(notes) >= 500:
            raise HTTPException(422, "This work has reached its 500 note limit.")
        notes.append({**note.model_dump(), "id": body.id or new_id(), "tags": list(dict.fromkeys(note.tags))})
    elif current and body.action in ("delete", "withdraw"):
        withdraw(s, item, current)
        if body.action == "delete":
            notes.remove(current)
    elif current and body.action in ("preview", "transfer"):
        preview = promotion(s, item, shelf, current, body)
        if preview:
            return preview
    else:
        raise HTTPException(422, "Choose a current note and valid action.")

    # SQLite ignores FOR UPDATE. Compare the revision in the write itself on both engines.
    try:
        if shelf.revision:
            with s.no_autoflush:
                changed = s.execute(update(ReadingShelf).where(
                    col(ReadingShelf.receipt_id) == key, col(ReadingShelf.revision) == body.revision
                ).values(revision=body.revision + 1, notes=notes, cutoff=shelf.cutoff, analysis=shelf.analysis,
                         transfer=shelf.transfer).execution_options(synchronize_session=False))
            if changed.rowcount != 1:  # type: ignore[attr-defined]
                raise HTTPException(409, "Reopen the changed work.")
        else:
            shelf.revision = 1
            shelf.notes = notes
            s.add(shelf)
        s.flush()
        s.refresh(shelf)
        result = view(shelf)
        s.commit()
    except IntegrityError as exc:
        s.rollback()
        raise HTTPException(409, "Reading receipt changed. Reopen the work.") from exc
    return result
