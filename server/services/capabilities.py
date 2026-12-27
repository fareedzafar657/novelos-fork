"""Evaluate declared mechanics. Missing measurements never receive a fictional default."""

from ..models.world_events import World
from .chronology import combine, interval, result


def evaluate(world: World, states: dict[str, str]) -> list[dict]:
    skills = {s.id: s for s in world.skills}
    events = {e.id: e for e in world.events}
    uses = {u.id: u for u in world.uses}
    pending = dict(uses)
    reports: dict[str, dict] = {}
    while pending:
        ready = [u for u in pending.values() if u.previous not in pending]
        if not ready:
            for u in pending.values():
                reports[u.id] = result("uncertain", "Circular resource history.", u.evidence, id=u.id, checks={})
            break
        for use in ready:
            del pending[use.id]
            skill = skills.get(use.skill)
            event = events.get(use.event)
            when = interval(event)
            if not skill or not event or event.kind != "use" or not when:
                reports[use.id] = result(
                    "uncertain", "Missing rule or dated use event.", use.evidence, id=use.id, checks={}
                )
                continue
            refs = [use.evidence, skill.evidence, event.evidence]
            checks = {"event": result(states[event.id], "Event prerequisites.", *refs)}
            if skill.training is not None:
                training = events.get(use.training or "")
                trained = interval(training)
                status = "uncertain"
                if use.interrupted:
                    status = "impossible"
                elif (
                    training
                    and trained
                    and training.kind == "training"
                    and training.actor == event.actor
                    and event.actor
                ):
                    if trained[0] > when[1] or (use.completed is not None and use.completed < skill.training):
                        status = "impossible"
                    elif trained[1] <= when[0] and use.completed is not None:
                        status = states[training.id]
                checks["training"] = result(
                    status,
                    "Training interrupted."
                    if use.interrupted
                    else f"Needs {skill.training} completed minutes by the same actor.",
                    *refs,
                    training.evidence if training else "",
                )
            for key in ("access", "inheritance", "equipment"):
                requirement = getattr(skill, key)
                if requirement:
                    present = getattr(use, key)
                    status = "uncertain" if present is None else "possible" if present else "impossible"
                    checks[key] = result(status, f"Requires {requirement}.", *refs)
            available = use.available
            if use.previous:
                prev = uses.get(use.previous)
                prior = reports.get(use.previous)
                previous_event = events.get(prev.event) if prev else None
                earlier = interval(previous_event)
                available = None
                if not (
                    prev
                    and previous_event
                    and previous_event.actor == event.actor
                    and event.actor
                    and prior
                    and prior["status"] == "possible"
                    and earlier
                ):
                    checks["previous"] = result("uncertain", "Prior use by this actor is unverified.", *refs)
                else:
                    elapsed = (
                        (when[0] - earlier[1]).total_seconds() / 60,
                        (when[1] - earlier[0]).total_seconds() / 60,
                    )
                    minimum = skill.recovery if prev.skill == skill.id and skill.recovery else 0
                    status = (
                        "impossible"
                        if elapsed[1] < minimum
                        else "uncertain"
                        if elapsed[0] < minimum
                        else "possible"
                    )
                    checks["recovery"] = result(
                        status,
                        f"Requires {minimum} minutes since {prev.id}.",
                        *refs,
                        prev.evidence,
                        previous_event.evidence,
                    )
                    if prior.get("remaining") is not None and skills[prev.skill].resource == skill.resource:
                        available = prior["remaining"] + use.restored
            if skill.resource:
                status = (
                    "uncertain"
                    if available is None or skill.cost is None
                    else "possible"
                    if available >= skill.cost
                    else "impossible"
                )
                checks["resource"] = result(
                    status, f"{skill.resource} available {available}, cost {skill.cost}.", *refs
                )
            if skill.counters:
                status = (
                    "uncertain"
                    if not use.counter
                    else "impossible"
                    if use.counter.casefold() in {c.casefold() for c in skill.counters}
                    else "possible"
                )
                checks["counter"] = result(status, f"Active counter: {use.counter or 'unknown'}.", *refs)
            waiver = use.exception
            if waiver and waiver.scope in checks:
                original = checks[waiver.scope]
                checks[waiver.scope] = result("possible", waiver.reason, waiver.evidence, original=original)
            status = combine(list(checks.values()))
            remaining = None
            if (
                status == "possible"
                and available is not None
                and skill.cost is not None
                and available >= skill.cost
            ):
                remaining = available - skill.cost
            reports[use.id] = result(status, skill.label, *refs, id=use.id, checks=checks, remaining=remaining)
    return [reports[u.id] for u in world.uses]
