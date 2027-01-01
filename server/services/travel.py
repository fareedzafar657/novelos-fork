"""Single-route elapsed times, historical availability and inclusive appointment deadlines."""

import math
from datetime import datetime, timedelta

from ..models.world_events import Journey, Route, World, clock
from .chronology import Window, active, age, combine, dates, deadline, interval, result, stamp


def duration(route: Route) -> tuple[int, int] | None:
    if route.minimum is not None:
        low = route.minimum
        high = route.maximum if route.maximum is not None else low
    elif route.distance is not None and route.slow and route.fast:
        high_raw = route.distance / route.slow * 60
        if high_raw > 5256000:
            return None
        low, high = math.ceil(route.distance / route.fast * 60), math.ceil(high_raw)
    else:
        return None
    return low + route.rest, high + route.rest


def schedule(start: Window, route: Route, bounds: tuple[int, int]) -> tuple[Window | None, str]:
    low, high = bounds
    first = low if route.gate_after is None else route.gate_after
    last = high if route.gate_after is None else (route.gate_latest if route.gate_latest is not None else first)
    # The remaining leg cannot have a negative or reversed duration range.
    if first > low or high - last < low - first:
        return None, "Checkpoint time is inconsistent with route duration."
    arrival: list[datetime] = []
    for depart, minutes, passed in zip(start, (low, high), (first, last), strict=True):
        eta = depart + timedelta(minutes=minutes)
        gate = depart + timedelta(minutes=passed)
        if route.closes and gate >= clock(route.closes):
            if not route.reopens:
                earliest = f"Earliest arrival {stamp(arrival[0])}. " if arrival else ""
                return None, earliest + "Gate closes during or before passage. Reopening unknown."
            eta += max(timedelta(), clock(route.reopens) - gate)
        arrival.append(eta)
    return (arrival[0], arrival[1]), "Travel includes stated rest and any wait for reopening."


def evaluate(world: World, trip: Journey, states: dict[str, str]) -> dict:
    events = {e.id: e for e in world.events}
    places = {p.id: p for p in world.places}
    start = events.get(trip.departure)
    route = next((r for r in world.routes if r.id == trip.route), None)
    window = interval(start)
    refs = [trip.evidence, start.evidence if start else "", route.evidence if route else ""]
    bounds = duration(route) if route else None
    if not route or not window or not start or start.kind != "departure" or not bounds:
        return result(
            "uncertain",
            "Supply a departure, route and duration or distance with both speeds.",
            *refs,
            id=trip.id,
            arrival=[],
            ages=[],
            checks={},
        )
    arrival, note = schedule(window, route, bounds)
    if arrival is None:
        return result("uncertain", note, *refs, id=trip.id, arrival=[], ages=[], checks={})
    transit = window[0], arrival[1]
    checks = {
        "departure": result(states[start.id], "Departure prerequisites.", start.evidence),
        "route": result(active(route, transit), "Route validity during transit.", route.evidence),
    }
    if start.place and start.place != route.origin:
        checks["origin"] = result("impossible", "Departure and route start differ.", *refs)
    for key, at in [(route.origin, window), (route.destination, arrival), *((k, transit) for k in route.via)]:
        place = places.get(key)
        checks["place " + key] = result(
            active(place, at) if place else "uncertain",
            f"Historical availability of {key}.",
            place.evidence if place else route.evidence,
        )
        if place:
            refs.append(place.evidence)
            if place.territory:
                territory = places.get(place.territory)
                checks["territory " + key] = result(
                    active(territory, at) if territory and territory.kind == "territory" else "uncertain",
                    f"Territory of {key} in this era.",
                    territory.evidence if territory else place.evidence,
                )
    status = combine(list(checks.values()))
    if status != "possible":
        return result(
            status, "Review route and event dependencies.", *refs, id=trip.id, arrival=[], ages=[], checks=checks
        )
    birth = events.get(trip.birth or "")
    if birth:
        refs.append(birth.evidence)
    ages = age(birth, arrival) if birth and states[birth.id] == "possible" else []
    if trip.birth and not ages:
        checks["age"] = result("uncertain", "Verify the date of birth and its prerequisites.", *refs)
    for name in ("registration", "lesson", "exam"):
        key = getattr(trip, name)
        if key:
            limit = events.get(key)
            checks[name] = deadline(arrival, limit if states.get(key) == "possible" else None, *refs)
            if limit and limit.place and limit.place != route.destination:
                checks[name] = result(
                    "uncertain", "No onward route to this appointment.", *refs, limit.evidence, guaranteed=False
                )
    if trip.registration and trip.exam:
        registration = checks["registration"]
        rule = trip.exception
        if rule and rule.scope == "registration":
            registration = result("possible", rule.reason, rule.evidence, guaranteed=True)
            checks["registration waiver"] = registration
        exam = checks["exam"]
        checks["eligibility"] = result(
            combine([registration, exam]),
            "Timing only. Attendance remains unconfirmed.",
            *registration["evidence"],
            *exam["evidence"],
            guaranteed=registration["guaranteed"] and exam["guaranteed"],
        )
    report = None
    if trip.courier is not None:
        delay = timedelta(minutes=trip.courier)
        report = arrival[0] + delay, arrival[1] + delay
        if trip.exam:
            checks["report by exam"] = deadline(
                report, events.get(trip.exam) if states.get(trip.exam) == "possible" else None, *refs
            )
    return result(
        "possible",
        note,
        *refs,
        id=trip.id,
        arrival=dates(arrival),
        ages=ages,
        delivery_window=dates(report),
        checks=checks,
    )


def search(world: World, query: str, at: str | None) -> list[dict]:
    time = (clock(at), clock(at)) if at else None
    needle = query.strip().casefold()
    rows: list[dict] = []
    matched: set[str] = set()
    for place in world.places:
        if active(place, time) == "impossible":
            continue
        if any(
            needle in term.casefold() for term in [place.label, place.id, *place.aliases, place.territory or ""]
        ):
            matched.add(place.id)
            rows.append(place.model_dump())
    for route in world.routes:
        if active(route, time) == "impossible":
            continue
        if (
            needle in route.label.casefold()
            or needle in route.id.casefold()
            or matched.intersection([route.origin, route.destination, *route.via])
        ):
            rows.append({"kind": "route", **route.model_dump()})
    return rows
