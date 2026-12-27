"""Private advisory reports. No job dispatch, agent prompts, or manuscript writes."""

import random
import time
from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select, update

from ..db import get_session
from ..models import Chapter, ChapterVersion, ManuscriptReview
from ..models.manuscript_review import Choice, Config, Request
from ..services import review_schedule as review
from ..services.span_origins import spans, units
from .projects import get_project
from .universes import private

router = APIRouter(tags=["manuscript review"], dependencies=[Depends(private)])
ROOT = "/projects/{pid}/manuscript-review"


def read(s, pid, lock=False):
    get_project(s, pid)
    row = s.get(ManuscriptReview, pid, with_for_update=lock, populate_existing=True)
    return (row.serial, row.state) if row else (0, {"rules": review.defaults(), "turns": []})


def write(s: Session, pid: str, serial: int, state: dict):
    if serial:
        result: Any = s.execute(
            update(ManuscriptReview)
            .where(col(ManuscriptReview.project_id) == pid, col(ManuscriptReview.serial) == serial)
            .values(serial=serial + 1, state=state)
        )
        if not result.rowcount:
            raise HTTPException(409, "Review changed. Refresh and retry.")
    else:
        s.add(ManuscriptReview(project_id=pid, serial=1, state=state))
    try:
        s.commit()
    except IntegrityError:
        s.rollback()
        raise HTTPException(409, "Refresh review controls.") from None


@router.get(ROOT + "/timing")
def timing(pid: str, s: Session = Depends(get_session)):
    _, state = read(s, pid)
    rules = list(state["rules"].values())
    return {
        t: min((r["seconds"] for r in rules if r["enabled"] and t in r["triggers"]), default=0)
        for t in (*review.AUTO, "preview")
    }


@router.get(ROOT)
def controls(pid: str, s: Session = Depends(get_session)):
    serial, state = read(s, pid)
    book = review.Snapshot(s, pid)
    current = state.get("fingerprint") == book.fingerprint
    return {
        "serial": serial,
        "rules": state["rules"],
        "turns": state["turns"],
        "choices": state.get("choices", []),
        "report": state.get("report") if current else None,
        "fingerprint": book.fingerprint,
        "stale": bool(state.get("report")) and not current,
        "chapters": [
            {
                "id": c.id,
                "number": c.number,
                "revision": c.revision,
                "title": c.title,
                **{k: len(v) for k, v in units(c.text).items()},
            }
            for c in book.chapters
        ],
    }


@router.post(ROOT + "/configure")
def configure(pid: str, body: Config, s: Session = Depends(get_session)):
    serial, state = read(s, pid, True)
    if body.serial != serial:
        raise HTTPException(409, "Review changed. Refresh first.")
    if set(body.rules) != set(review.CHECKS):
        raise HTTPException(422, "Provide each review rule.")
    data = body.model_dump(exclude={"serial"})
    try:
        review.Snapshot(s, pid).dialogue(data["turns"], 1)
    except ValueError:
        raise HTTPException(409, "Remove stale dialogue annotations before saving.") from None
    write(s, pid, serial, {**data, "choices": state.get("choices", [])})
    return {"serial": serial + 1}


@router.post(ROOT + "/run")
def run(pid: str, body: Request, s: Session = Depends(get_session)):
    trigger = body.trigger
    transient = trigger in ("preview", "chapter", "scene")
    serial, state = read(s, pid, not transient)
    rules = state["rules"]
    times = state.get("times", {}).copy()
    now = time.time()
    due = [
        key
        for key, r in rules.items()
        if r["enabled"]
        and trigger in r["triggers"]
        and (trigger not in review.AUTO or now - times.get(trigger + "/" + key, 0) >= r["seconds"])
    ]
    waiting = {k for k, r in rules.items() if r["enabled"] and trigger in r["triggers"] and k not in due}
    if not due:
        return {"deferred": bool(waiting), "ran": [], "complete": False, "skipped": list(rules), "checks": {}}
    book = review.Snapshot(s, pid)
    selected = book.select(body)
    same = book.fingerprint == state.get("fingerprint")
    checks = {} if transient or not same else state["report"]["checks"].copy()
    ran = []
    for key in due:
        if trigger in ("realtime", "background") and key in checks and not checks[key]["failed"]:
            continue
        ran.append(key)
        try:
            result = book.check(key, selected, rules[key], state["turns"], body)
        except Exception:
            review.LOG.warning("Incomplete manuscript pass for %s", key)
            result = {
                "failed": True,
                "covered": [],
                "turns": [],
                "findings": [],
                "skipped": [
                    {"chapter": ch.number, "reason": "Check failed. Refresh source data and annotations."}
                    for ch in selected
                ],
            }
        checks[key] = {**result, "trigger": trigger, "at": now}
        times[trigger + "/" + key] = now
    deferred = bool(waiting.difference(checks))
    if not ran:
        return {"deferred": deferred, "ran": [], "complete": False, "skipped": list(rules), "checks": {}}
    s.expire_all()
    if review.Snapshot(s, pid).fingerprint != book.fingerprint or read(s, pid)[0] != serial:
        raise HTTPException(409, "Inputs changed. Discarded this review.")
    missing = [k for k in rules if k not in checks]
    complete = (
        bool(selected)
        and not transient
        and not missing
        and all(not r["failed"] and not r["skipped"] for r in checks.values())
    )
    report = {
        "fingerprint": book.fingerprint,
        "ran": ran,
        "deferred": deferred,
        "complete": complete,
        "checks": checks,
        "skipped": missing,
    }
    if not transient:
        write(s, pid, serial, {**state, "report": report, "fingerprint": book.fingerprint, "times": times})
    return report


def alternatives(s, pid, chapter):
    ch = s.get(Chapter, chapter)
    if not ch or ch.project_id != pid:
        raise HTTPException(404, "Chapter unavailable.")
    return {
        v.id: v
        for v in s.exec(select(ChapterVersion).where(ChapterVersion.chapter_id == chapter))
        if v.text.strip()
    }


@router.get(ROOT + "/blind/{chapter}")
def blind(pid: str, chapter: str, s: Session = Depends(get_session)):
    rows = alternatives(s, pid, chapter)
    distinct = list({v.text: v for v in rows.values()}.values())
    if len(distinct) < 2:
        raise HTTPException(422, "Save at least two different chapter versions first.")
    return [{"id": v.id, "text": v.text} for v in random.SystemRandom().sample(distinct, 2)]


@router.post(ROOT + "/blind/{chapter}")
def choose(pid: str, chapter: str, body: Choice, s: Session = Depends(get_session)):
    serial, state = read(s, pid, True)
    rows = alternatives(s, pid, chapter)
    if len({rows[key].text for key in body.versions if key in rows}) != 2:
        raise HTTPException(409, "Alternatives changed.")
    # Reveal recorded span classifications only after submission. A version's
    # producer may have changed just one word of a mixed manuscript.
    origins = [
        sorted({span["origin"] for span in spans(rows[key].text, rows[key].origins)})
        for key in body.versions
    ]
    entry = {**body.model_dump(), "chapter": chapter, "at": time.time(), "origins": origins}
    write(s, pid, serial, {**state, "choices": [*state.get("choices", []), entry]})
    return entry
