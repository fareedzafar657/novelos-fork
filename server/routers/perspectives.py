"""Local author history and point-in-time comparisons."""

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import update
from sqlmodel import Session, col, select

from ..db import get_session
from ..models import WorldTimeline
from ..models.perspectives import Addition
from ..models.world_events import Key
from ..services.character_state import History, current, timeline
from .projects import get_project
from .universes import private

router = APIRouter(tags=["perspectives"], dependencies=[Depends(private)])
ROOT = "/projects/{pid}/perspectives"


@router.get(ROOT)
def read(
    pid: str,
    variant: Key = "main",
    event: Key | None = None,
    before: Key | None = None,
    s: Session = Depends(get_session),
):
    get_project(s, pid)
    row = timeline(s, pid, variant)
    variants = sorted(
        {"main", *s.exec(select(WorldTimeline.variant).where(WorldTimeline.project_id == pid)).all()}
    )
    if not row:
        return {
            "variants": variants,
            "events": [],
            "revision": 0,
            "entries": [],
            "active": [],
            "previous": [],
            "stale": [],
            "valid": [],
            "timeline_revision": 0,
        }
    history = History(s, row)
    return {
        "variants": variants,
        "events": [
            {
                **e.model_dump(
                    include={"id", "label", "earliest", "chapter", "revision", "kind", "actor", "about"}
                ),
                "number": history.numbers.get(e.chapter or ""),
            }
            for e in sorted(history.events.values(), key=lambda e: (e.earliest or "", e.order, e.id))
        ],
        "revision": row.perspective_revision,
        "timeline_revision": row.revision,
        "entries": list(history.entries.values()),
        "active": list(history.state(event or "")),
        "previous": list(history.state(before or "")),
        "valid": sorted(history.valid),
        "stale": sorted(history.stale),
    }


@router.post(ROOT)
def record(pid: str, body: Addition, s: Session = Depends(get_session)):
    get_project(s, pid)
    row = current(s, pid, body)
    record = History(s, row).append(body.entry)
    changed = s.execute(
        update(WorldTimeline)
        .where(
            col(WorldTimeline.id) == row.id,
            col(WorldTimeline.revision) == body.timeline_revision,
            col(WorldTimeline.perspective_revision) == body.revision,
        )
        .values(perspectives={**row.perspectives, body.entry.id: record}, perspective_revision=body.revision + 1)
    )
    if changed.rowcount != 1:  # type: ignore[attr-defined]
        raise HTTPException(409, "History changed. Reload before continuing.")
    s.commit()
    return {"revision": body.revision + 1}
