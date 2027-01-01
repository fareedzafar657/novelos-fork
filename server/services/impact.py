"""Compare explicit alternatives. Never infer attendance, a new belief or a manuscript edit."""

from collections import deque
from copy import deepcopy

from fastapi import HTTPException
from pydantic import ValidationError

from ..models.branches import Proposal
from ..models.world_events import World
from . import chronology
from .character_state import Evidence

GROUPS = ("events", "places", "routes", "journeys", "skills", "uses")


def index(world: World) -> dict:
    return {f"{group}/{r.id}": r.model_dump() for group in GROUPS for r in getattr(world, group)}


def propose(base: World, other: World, request: Proposal) -> tuple[World, dict]:
    old, new = index(base), index(other)
    choices = {
        k: {"before": old.get(k), "after": new.get(k)}
        for k in sorted(old.keys() | new.keys())
        if old.get(k) != new.get(k)
    }
    selected = set(choices if request.selected is None else request.selected)
    if selected - choices.keys():
        raise HTTPException(409, "An alternative changed. Preview the selection again.")
    for k in sorted(selected):
        if k in new:
            old[k] = new[k]
        else:
            del old[k]
    try:
        return World.model_validate(
            {g: [v for k, v in old.items() if k.startswith(g + "/")] for g in GROUPS}
        ), choices
    except ValidationError:
        raise HTTPException(422, "Selected changes exceed timeline limits.") from None


def dependencies(world: World, records: dict) -> dict[str, set[str]]:
    """Use typed keys because IDs need only be unique inside their own section."""
    links: dict[str, set[str]] = {}

    def link(target: str, group: str, *ids):
        for key in ids:
            if key:
                links.setdefault(target, set()).add(f"{group}/{key}")

    actions: dict[str, list[str]] = {}
    for use in world.uses:
        actions.setdefault(use.event, []).append(use.id)
    for e in world.events:
        link("events/" + e.id, "events", *e.requires, *e.alternatives, e.about, e.birth)
        # Follow later callbacks to a disputed use without assuming they must be rewritten.
        for key in (*e.requires, *e.alternatives, e.about):
            link("events/" + e.id, "uses", *actions.get(key or "", []))
        link("events/" + e.id, "places", e.place)
    for p in world.places:
        link("places/" + p.id, "places", p.territory)
    for r in world.routes:
        link("routes/" + r.id, "places", r.origin, r.destination, *r.via)
    for j in world.journeys:
        link("journeys/" + j.id, "routes", j.route)
        link("journeys/" + j.id, "events", j.departure, j.birth, j.exam, j.registration, j.lesson)
        if j.attendance:
            link("events/" + j.attendance, "journeys", j.id)
    for u in world.uses:
        link("uses/" + u.id, "events", u.event, u.training)
        link("uses/" + u.id, "skills", u.skill)
        link("uses/" + u.id, "uses", u.previous)
    for key, value in records.items():
        a = value["entry"]
        link("perspectives/" + key, "events", a["event"])
        link("perspectives/" + key, "uses", *actions.get(a["event"], []))
        link("perspectives/" + key, "perspectives", a.get("source"), a.get("replaces"))
    return links


def findings(world: World, records: dict, anchors: dict) -> dict:
    view = chronology.evaluate(world, anchors)
    report = {}
    for group, section in [("events", "chronological"), ("journeys", "journeys"), ("uses", "uses")]:
        for item in view[section]:
            report[group + "/" + item["id"]] = item
    for key, parents in dependencies(world, records).items():
        disputed = [k for k in parents if k.startswith("uses/") and report.get(k, {}).get("status") != "possible"]
        if disputed and key.startswith("events/"):
            report[key]["review"] = sorted(disputed)
    history = Evidence(world, view["chronological"], records)
    for key, a in history.entries.items():
        stale = key in history.stale
        report["perspectives/" + key] = {
            "status": "uncertain" if stale else "supported",
            "reason": "Recheck the event or source."
            if stale
            else "Independent record retained."
            if not a.source
            else "Source retained.",
            "evidence": [a.evidence],
            "label": f"{a.observer} / {a.kind} / {a.text}",
            "relationship": f"{a.observer} to {a.audience} / {a.layer} {a.dimension} {a.score}"
            if a.dimension
            else None,
            "event": a.event,
        }
    return report


def compare(
    base: World,
    world: World,
    records: dict,
    withdraw: list[str],
    anchors: dict,
    *,
    current: dict | None = None,
    frozen: dict | None = None,
):
    if set(withdraw) - records.keys():
        raise HTTPException(409, "Witness record changed.")
    old, new = index(base), index(world)
    original = dependencies(base, records)
    links = dependencies(world, current if current is not None else records)
    direct = {k for k in old.keys() | new.keys() if old.get(k) != new.get(k)}
    direct.update("perspectives/" + k for k in withdraw)
    if current is not None:
        direct.update(
            "perspectives/" + k for k in records.keys() | current.keys() if records.get(k) != current.get(k)
        )
    if frozen is not None:
        direct.update(
            "events/" + e.id for e in world.events if e.chapter and anchors.get(e.chapter) != frozen.get(e.chapter)
        )
    children: dict[str, set[str]] = {}
    for graph in (original, links):
        for target, parents in graph.items():
            for parent in parents:
                children.setdefault(parent, set()).add(target)
    queue = deque(sorted(direct))
    distance = dict.fromkeys(direct, 0)
    while queue:
        source = queue.popleft()
        for child in children.get(source, ()):
            if child not in distance:
                distance[child] = distance[source] + 1
                queue.append(child)
    # Withdrawing evidence removes only its explicit descendants, not matching text.
    kept = deepcopy(records)
    pending = list(withdraw)
    while pending:
        key = pending.pop()
        if kept.pop(key, None):
            pending.extend(k.split("/", 1)[1] for k in children.get("perspectives/" + key, ()))
    if current is not None:
        kept = current
    before = findings(base, records, frozen if frozen is not None else anchors)
    after = findings(world, kept, anchors)
    rows = []
    for key in sorted(
        old.keys() | new.keys() | before.keys() | after.keys(), key=lambda k: (distance.get(k, 99999), k)
    ):
        row = new.get(key) or old.get(key) or after.get(key) or before.get(key, {})
        effects = sorted((original.get(key, set()) | links.get(key, set())) & distance.keys())
        left, right = old.get(key, {}), new.get(key, {})
        fields = {
            name: [left.get(name), right.get(name)]
            for name in sorted(left.keys() | right.keys())
            if left.get(name) != right.get(name)
        }
        rows.append(
            {
                "fields": fields,
                "key": key,
                "label": row.get("label", key),
                "chapter": row.get("chapter"),
                "scene": row.get("scene"),
                "depth": distance.get(key),
                "causes": effects,
                "before": before.get(key, {}),
                "after": after.get(key, {}),
                "removed": key not in new and key not in after,
            }
        )
    return rows, kept
