"""Owner-only timeline drafts. Preview is read-only and alternatives never replace main."""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import load_only
from sqlmodel import Session, col, select

from ..db import get_session
from ..models import Chapter, UniverseMembership, UniverseRelease, WorldTimeline
from ..models.world_events import Key, Stamp, Strict, World
from ..services import chronology, travel
from .projects import get_project
from .universes import private

router = APIRouter(tags=["timeline"], dependencies=[Depends(private)])
ROOT = "/projects/{pid}/timeline"


class Scenario(Strict):
    world: World
    variant: Key = "main"
    revision: int = Field(default=0, ge=0)
    query: str = Field(default="", max_length=240)
    at: Stamp | None = None


def view(s: Session, pid: str, request: Scenario) -> dict:
    chapters = s.exec(
        select(Chapter)
        .where(Chapter.project_id == pid)
        .options(
            load_only(
                Chapter.id, Chapter.title, Chapter.number, Chapter.revision, Chapter.doc  # type: ignore[arg-type]  # SQLModel fields are mapped descriptors.
            )
        )
        .order_by(col(Chapter.number))
    ).all()
    anchors = chronology.anchors(chapters)
    return {
        **request.model_dump(),
        "report": chronology.evaluate(request.world, anchors),
        "matches": travel.search(request.world, request.query, request.at),
        "chapters": [
            {
                "id": c.id,
                "number": c.number,
                "title": c.title,
                "revision": c.revision,
                "blocks": sorted(anchors[c.id][1]),
            }
            for c in chapters
        ],
        "variants": sorted(
            {"main", *s.exec(select(WorldTimeline.variant).where(WorldTimeline.project_id == pid)).all()}
        ),
    }


@router.get(ROOT)
def read(pid: str, variant: Key = "main", s: Session = Depends(get_session)):
    get_project(s, pid)
    row = s.exec(
        select(WorldTimeline).where(WorldTimeline.project_id == pid, WorldTimeline.variant == variant)
    ).first()
    if row:
        return view(s, pid, Scenario(world=World.model_validate(row.data), revision=row.revision, variant=variant))
    membership = s.exec(select(UniverseMembership).where(UniverseMembership.project_id == pid)).first()
    release = s.get(UniverseRelease, membership.release_id) if membership else None
    seed = release.config.get("world") if release else {}
    return view(s, pid, Scenario(world=World.model_validate(seed or {}), variant=variant))


@router.post(ROOT + "/preview")
def preview(pid: str, body: Scenario, s: Session = Depends(get_session)):
    get_project(s, pid)
    return view(s, pid, body)


@router.post(ROOT)
def save(pid: str, body: Scenario, s: Session = Depends(get_session)):
    get_project(s, pid)
    data = body.world.model_dump()
    if body.revision:
        changed = s.execute(
            update(WorldTimeline)
            .where(
                col(WorldTimeline.project_id) == pid,
                col(WorldTimeline.variant) == body.variant,
                col(WorldTimeline.revision) == body.revision,
            )
            .values(data=data, revision=body.revision + 1)
        )
        if changed.rowcount != 1:  # type: ignore[attr-defined]
            raise HTTPException(409, "Timeline changed. Reload or save a new alternative.")
    else:
        s.add(WorldTimeline(project_id=pid, variant=body.variant, data=data, revision=1))
    try:
        s.flush()
        response = view(s, pid, body.model_copy(update={"revision": body.revision + 1}))
        s.commit()
        return response
    except IntegrityError:
        s.rollback()
        raise HTTPException(409, "This timeline already exists. Reload or choose a new name.") from None
