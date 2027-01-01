"""Local Voice Lab controls. No provider calls, chapter writes or private reference queries."""

from collections import Counter

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from ..db import get_session
from ..models import Suggestion, VoiceLayer
from ..models.voice_profiles import Compare, ExceptionNote, Review, Revision, Save
from ..services import profile_versions as pv
from ..services import span_origins
from ..services.release_review import digest
from .projects import get_project
from .universes import private

router = APIRouter(tags=["voice profiles"], dependencies=[Depends(private)])
ROOT = "/projects/{pid}/voice/scopes"


def checked(s: Session, pid: str, key: str, revision: int | None = None):
    layer = s.get(VoiceLayer, key, with_for_update=revision is not None)
    if not layer or layer.project_id != pid:
        raise HTTPException(404, "Profile unavailable.")
    if revision is not None and layer.revision != revision:
        raise HTTPException(409, "Profile changed. Refresh before editing.")
    return layer


def summary(layer: VoiceLayer):
    return {
        "id": layer.id,
        "revision": layer.revision,
        "settings": layer.config["settings"],
        "exceptions": layer.config["exceptions"],
        "versions": layer.versions,
    }


@router.get(ROOT + "/options")
def options(pid: str, s: Session = Depends(get_session)):
    get_project(s, pid)
    rows = s.exec(select(VoiceLayer).where(VoiceLayer.project_id == pid))
    return [
        {
            "id": v.id,
            "revision": v.revision,
            "name": v.config["settings"]["name"],
            "scope": v.config["settings"]["scope"],
            "language": v.config["settings"]["language"],
        }
        for v in rows
    ]


@router.post(ROOT + "/sync")
def sync(pid: str, s: Session = Depends(get_session)):
    get_project(s, pid)
    pv.refresh(s, pid, "Source changes")
    s.commit()
    lib = pv.Library(s, pid)
    feedback = Counter(
        s.exec(select(Suggestion.status).where(Suggestion.project_id == pid, Suggestion.kind == "voice")).all()
    )
    layers = s.exec(select(VoiceLayer).where(VoiceLayer.project_id == pid).order_by(col(VoiceLayer.id)))
    return {
        "profiles": [summary(v) for v in layers],
        "manuscript": lib.language,
        "chapters": [
            {
                "id": ch.id,
                "number": ch.number,
                "title": ch.title,
                "revision": ch.revision,
                "counts": {k: len(v) for k, v in span_origins.units(ch.text).items()},
            }
            for ch in lib.chapters.values()
        ],
        "samples": [{"id": v.id, "title": v.title} for v in lib.samples.values()],
        "feedback": {"accepted": feedback["accepted"], "dismissed": feedback["dismissed"]},
    }


def commit(s: Session, layer: VoiceLayer):
    s.add(layer)
    try:
        s.commit()
    except IntegrityError:
        s.rollback()
        raise HTTPException(409, "This language and scope already have a profile with this name.") from None
    return summary(layer)


@router.post(ROOT)
def save(pid: str, body: Save, s: Session = Depends(get_session)):
    get_project(s, pid)
    cfg = body.settings
    identity = digest([cfg.scope, cfg.language, cfg.name, cfg.listener])
    if body.id:
        layer = checked(s, pid, body.id, body.revision)
        if layer.identity != identity:
            raise HTTPException(422, "Create a separate profile for a different scope, language or speaker.")
    elif body.revision:
        raise HTTPException(409, "Choose a profile first.")
    else:
        layer = VoiceLayer(project_id=pid, identity=identity, revision=0)
    lib = pv.Library(s, pid)
    if cfg.automatic and cfg.language != lib.language:
        raise HTTPException(422, "Automatic analysis requires the current manuscript language.")
    layer.config = {
        "settings": cfg.model_dump(),
        "bindings": lib.bind(cfg),
        "exceptions": layer.config.get("exceptions", []),
    }
    pv.advance(layer, lib, "Edited" if body.id else "Created", True)
    return commit(s, layer)


@router.post(ROOT + "/{key}/reset", status_code=204)
def reset(pid: str, key: str, body: Revision, s: Session = Depends(get_session)):
    layer = checked(s, pid, key, body.revision)
    s.delete(layer)
    s.commit()


def current(layer: VoiceLayer, lib: pv.Library):
    if layer.versions[-1]["fingerprint"] != lib.analyze(layer.config)["fingerprint"]:
        raise HTTPException(409, "Profile inputs changed. Refresh to rebuild.")


@router.post(ROOT + "/{key}/compare")
def compare(pid: str, key: str, body: Compare, s: Session = Depends(get_session)):
    layer = checked(s, pid, key, body.revision)
    other = checked(s, body.project, body.other)
    if body.version > len(other.versions):
        raise HTTPException(404, "Profile version unavailable.")
    current(layer, pv.Library(s, pid))
    if body.version == other.revision:
        current(other, pv.Library(s, body.project))
    return pv.contrast(layer.versions[-1], other.versions[body.version - 1], layer.config["settings"]["muted"])


def target(lib: pv.Library, body: Review):
    ch, bounds = lib.resolve(body.passage)
    mark = digest([ch.id, body.passage.unit, body.passage.index, ch.text[slice(*bounds)]])
    return ch, bounds, mark


@router.post(ROOT + "/{key}/review")
def review(pid: str, key: str, body: Review, s: Session = Depends(get_session)):
    layer = checked(s, pid, key, body.revision)
    lib = pv.Library(s, pid)
    current(layer, lib)
    cfg = layer.config["settings"]
    ch, bounds, mark = target(lib, body)
    parts, weights = pv.extract(ch, bounds)
    data = {"language": lib.language, **pv.measure(parts, lib.language)}
    exception = next((r["reason"] for r in layer.config["exceptions"] if r["mark"] == mark), "")
    return {
        "exception": exception,
        "target": data,
        "weights": weights,
        "start": bounds[0],
        "end": bounds[1],
        **pv.contrast(layer.versions[-1], data, cfg["muted"], not exception and cfg["mode"] != "off"),
    }


@router.post(ROOT + "/{key}/exception")
def exception(pid: str, key: str, body: ExceptionNote, s: Session = Depends(get_session)):
    layer = checked(s, pid, key, body.revision)
    lib = pv.Library(s, pid)
    current(layer, lib)
    _, _, mark = target(lib, body)
    notes = [n for n in layer.config["exceptions"] if n["mark"] != mark]
    if body.reason:
        notes.append({"mark": mark, "reason": body.reason, "passage": body.passage.model_dump()})
    layer.config = {**layer.config, "exceptions": notes}
    pv.advance(layer, lib, "Exception changed", True)
    return commit(s, layer)
