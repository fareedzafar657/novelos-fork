"""Local story time. Nothing here advances story state or adds testimony to agent memory."""

from collections.abc import Sequence
from datetime import datetime

from sqlmodel import Session, select

from ..models import Chapter, WorldTimeline
from ..models.world_events import Event, Historical, Journey, World, clock

Window = tuple[datetime, datetime]


def anchors(chapters: Sequence[Chapter]) -> dict[str, tuple[int, set[str]]]:
    return {
        c.id: (
            c.revision,
            {
                b["attrs"]["blockId"]
                for b in (c.doc or {}).get("content", [])
                if isinstance(b, dict)
                and isinstance(b.get("attrs"), dict)
                and isinstance(b["attrs"].get("blockId"), str)
            },
        )
        for c in chapters
    }


def director_checks(s: Session, chapter: Chapter) -> list[dict]:
    # Private evidence stays in the owner timeline. No event labels enter agent context.
    row = s.exec(
        select(WorldTimeline).where(
            WorldTimeline.project_id == chapter.project_id, WorldTimeline.variant == "main"
        )
    ).first()
    if not row:
        return []
    world = World.model_validate(row.data)
    linked = {e.id for e in world.events if e.chapter == chapter.id}
    if not linked:
        return []
    report = evaluate(
        world, anchors(s.exec(select(Chapter).where(Chapter.project_id == chapter.project_id)).all())
    )
    relevant = [r for r in report["chronological"] if r["id"] in linked]
    relevant.extend(r for u, r in zip(world.uses, report["uses"], strict=True) if u.event in linked)
    for journey, trip in zip(world.journeys, report["journeys"], strict=True):
        if journey.departure in linked:
            relevant.append(trip)
            for key, finding in trip["checks"].items():
                if key == "registration" and "registration waiver" in trip["checks"]:
                    continue
                if key != "report by exam":
                    relevant.append(finding)
    state = combine(relevant)
    if state == "possible":
        return []
    return [
        {
            "key": f"world:{row.id}:{row.revision}:{chapter.id}:{state}",
            "severity": "critical" if state == "impossible" else "warning",
            "message": f"Timeline check is {state}. Review linked events in Timeline before drafting.",
        }
    ]


def stamp(value: datetime) -> str:
    return f"{value.year - 400:04d}" + value.isoformat(timespec="minutes")[4:]


def dates(window: Window | None) -> list[str]:
    return [stamp(t) for t in window] if window else []


def interval(event: Event | None) -> Window | None:
    if not event or not event.earliest:
        return None
    return clock(event.earliest), clock(event.latest or event.earliest)


def age(birth: Event | None, when: Window | None) -> list[int]:
    born = interval(birth)
    if not born or not when or not birth or birth.kind != "birth" or when[0] < born[1]:
        return []
    ages = []
    for at, start in ((when[0], born[1]), (when[1], born[0])):
        if (start.month, start.day) == (2, 29) and (at.month, at.day) == (2, 28):
            return []  # No implicit anniversary convention for a leap birth.
        ages.append(at.year - start.year - int((at.month, at.day) < (start.month, start.day)))
    return ages


def result(status: str, reason: str, *refs: str, **more) -> dict:
    return {"status": status, "reason": reason, "evidence": list(dict.fromkeys(r for r in refs if r)), **more}


def combine(checks: list[dict]) -> str:
    states = {check["status"] for check in checks}
    return "impossible" if "impossible" in states else "uncertain" if "uncertain" in states else "possible"


def deadline(when: Window | None, limit: Event | None, *refs: str) -> dict:
    bound = interval(limit)
    if not bound or not when or not limit or limit.kind in ("testimony", "read", "delivery"):
        return result("uncertain", "Missing time or independent deadline.", *refs, guaranteed=False)
    evidence = [*refs, limit.evidence]
    margin = [int((bound[0] - when[1]).total_seconds() / 60), int((bound[1] - when[0]).total_seconds() / 60)]
    if when[0] > bound[1]:
        return result(
            "impossible", "Even the earliest time is too late.", *evidence, guaranteed=False, margin=margin
        )
    guaranteed = when[1] <= bound[0]
    return result(
        "possible",
        "Every time fits." if guaranteed else "Only some times fit.",
        *evidence,
        guaranteed=guaranteed,
        margin=margin,
    )


def active(record: Historical, window: Window | None) -> str:
    if not window:
        return "uncertain" if record.since or record.until else "possible"
    if (record.since and window[1] < clock(record.since)) or (record.until and window[0] >= clock(record.until)):
        return "impossible"
    if (record.since and window[0] < clock(record.since)) or (record.until and window[1] >= clock(record.until)):
        return "uncertain"
    return "possible"


def events_report(world: World, anchors: dict[str, tuple[int, set[str]]]) -> list[dict]:
    events = {e.id: e for e in world.events}
    places = {p.id: p for p in world.places}
    from . import travel

    trips: dict[str, list[Journey]] = {}
    for journey in world.journeys:
        if journey.attendance:
            trips.setdefault(journey.attendance, []).append(journey)
    pending = dict(events)
    reports: dict[str, dict] = {}
    while pending:
        ready = [
            e
            for e in pending.values()
            if not any(k in pending for k in (*e.requires, *e.alternatives))
            and not (e.kind == "read" and e.about in pending)
            and not any(t.departure in pending or t.lesson in pending for t in trips.get(e.id, []))
        ]
        if not ready:
            for e in pending.values():
                reports[e.id] = result(
                    "uncertain",
                    "Dependency cycle or unresolved predecessor.",
                    e.evidence,
                    id=e.id,
                    window=dates(interval(e)),
                    ages=[],
                    checks=[],
                )
            break
        for e in ready:
            del pending[e.id]
            when = interval(e)
            checks = []
            if not when:
                checks.append(result("uncertain", "Date not established.", e.evidence))
            for trip in trips.get(e.id, []):
                # A missed appointment invalidates attendance, never the scheduled lesson itself.
                lesson = events.get(trip.lesson or "")
                departure = events.get(trip.departure)
                if (
                    not lesson
                    or lesson.kind != "lesson"
                    or e.kind != "training"
                    or not departure
                    or (departure.actor and departure.actor != e.actor)
                    or not when
                    or not lesson.earliest
                    or when[0] < clock(lesson.earliest)
                ):
                    checks.append(
                        result("uncertain", "Verify the lesson, trainee and training time.", trip.evidence)
                    )
                    continue
                states = {k: reports[k]["status"] if k in reports else "uncertain" for k in events}
                report = travel.evaluate(world, trip, states)
                check = report["checks"].get("lesson", report)
                status = check["status"]
                if status == "possible" and not check.get("guaranteed"):
                    status = "uncertain"
                checks.append(
                    result(
                        status,
                        "Training requires reaching the lesson. " + check["reason"],
                        trip.evidence,
                        lesson.evidence,
                    )
                )
            if e.chapter:
                anchor = anchors.get(e.chapter)
                if not anchor or anchor[0] != e.revision or (e.scene and e.scene not in anchor[1]):
                    checks.append(
                        result(
                            "uncertain", "Review the manuscript anchor. The scene or revision changed.", e.evidence
                        )
                    )
            place = places.get(e.place or "")
            if e.place:
                checks.append(
                    result(
                        active(place, when) if place else "uncertain",
                        f"Place in this era: {e.place}",
                        place.evidence if place else e.evidence,
                    )
                )
            alternatives: dict[str, str] = {}
            for key in (*e.requires, *e.alternatives):
                prev = events.get(key)
                before = interval(prev)
                if not before or not when or not prev or prev.kind == "testimony" or key not in reports:
                    if key in e.alternatives:
                        alternatives[key] = "uncertain"
                    if key in e.requires:
                        checks.append(result("uncertain", f"Unverified prerequisite {key}.", e.evidence))
                    continue
                state = (
                    "impossible"
                    if before[0] > when[1]
                    else "uncertain"
                    if before[1] > when[0]
                    else reports[key]["status"]
                )
                if key in e.requires:
                    checks.append(result(state, f"Requires {key} first.", prev.evidence, e.evidence))
                if key in e.alternatives:
                    alternatives[key] = state
            if alternatives:
                confirmed = [k for k, v in alternatives.items() if v == "possible"]
                unresolved = [k for k, v in alternatives.items() if v == "uncertain"]
                status = (
                    "possible"
                    if len(confirmed) >= e.needed
                    else "uncertain"
                    if len(confirmed) + len(unresolved) >= e.needed
                    else "impossible"
                )
                checks.append(
                    result(
                        status,
                        f"Needs {e.needed} independent event(s). In time: {', '.join(confirmed) or 'none'}. "
                        f"Unresolved: {', '.join(unresolved) or 'none'}.",
                        *(events[k].evidence for k in alternatives if k in events),
                    )
                )
            if e.kind == "testimony" and (not e.actor or not e.about or e.about not in events):
                checks.append(result("uncertain", "Witness or subject is missing.", e.evidence))
            if e.kind == "read":
                delivered = events.get(e.about or "")
                arrival = interval(delivered)
                if (
                    not delivered
                    or delivered.kind != "delivery"
                    or not arrival
                    or not when
                    or not e.actor
                    or (delivered.actor != e.actor)
                ):
                    checks.append(result("uncertain", "Missing delivery to this reader.", e.evidence))
                else:
                    state = (
                        "impossible"
                        if arrival[0] > when[1]
                        else "uncertain"
                        if arrival[1] > when[0]
                        else reports[delivered.id]["status"]
                    )
                    checks.append(result(state, "Delivery must precede reading.", delivered.evidence, e.evidence))
            birth = events.get(e.birth or "")
            ages = age(birth, when)
            if e.birth and not ages:
                checks.append(result("uncertain", "Birth date or age boundary unresolved.", e.evidence))
            note = (
                "Reported account only. No independent confirmation."
                if e.kind == "testimony"
                else "Recorded event."
            )
            reports[e.id] = result(
                combine(checks),
                note,
                e.evidence,
                birth.evidence if birth else "",
                id=e.id,
                window=dates(when),
                ages=ages,
                checks=checks,
            )
    return sorted(reports.values(), key=lambda row: (row["window"] or ["~"], row["id"]))


def evaluate(world: World, anchors: dict[str, tuple[int, set[str]]]) -> dict:
    from . import capabilities, travel

    reports = events_report(world, anchors)
    states = {row["id"]: row["status"] for row in reports}
    return {
        "chronological": reports,
        "narrative": [e.id for e in sorted(world.events, key=lambda e: (e.order, e.id))],
        "journeys": [travel.evaluate(world, journey, states) for journey in world.journeys],
        "uses": capabilities.evaluate(world, states),
    }
