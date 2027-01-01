"""Resolve signed-off character cues at a world event, independently of narrative order."""

from fastapi import HTTPException
from sqlalchemy.orm import load_only
from sqlmodel import Session, select

from ..models import Chapter, WorldTimeline
from ..models.perspectives import Entry, Lens, Version
from ..models.world_events import Event, World
from . import chronology


def timeline(s: Session, pid: str, variant: str) -> WorldTimeline | None:
    return s.exec(
        select(WorldTimeline)
        .where(WorldTimeline.project_id == pid, WorldTimeline.variant == variant)
        .execution_options(populate_existing=True)
    ).first()


def current(s: Session, pid: str, version: Version) -> WorldTimeline:
    row = timeline(s, pid, version.variant)
    if not row or row.revision != version.timeline_revision or row.perspective_revision != version.revision:
        raise HTTPException(409, "Timeline or perspectives changed. Reload before continuing.")
    return row


def end(e: Event):
    return e.latest or e.earliest or ""


def reached(e: Event, at: Event) -> bool:
    # Narrative order cannot establish access between simultaneous events.
    return e.id == at.id or end(e) < (at.earliest or "")


class Evidence:
    def __init__(self, world: World, reports: list[dict], records: dict):
        self.events = {e.id: e for e in world.events}
        self.valid = {r["id"] for r in reports if r["status"] == "possible"}
        self.load_records(records)

    def load_records(self, records: dict):
        self.entries = {k: Entry.model_validate(v["entry"]) for k, v in records.items()}
        self.stale = {
            k
            for k, e in self.entries.items()
            if e.event not in self.valid or records[k]["anchor"] != self.anchor(self.events[e.event])
        }

        # A stale prerequisite also invalidates changes and reports derived from it.
        while True:
            dependents = {k for k, a in self.entries.items() if a.source in self.stale or a.replaces in self.stale}
            if dependents <= self.stale:
                break
            self.stale.update(dependents)

    def anchor(self, e: Event):
        def snapshot(event: Event):
            # Keep existing anchors stable when no alternative causes were declared.
            return event.model_dump(exclude=set() if event.alternatives else {"alternatives", "needed"})

        return [snapshot(e), snapshot(self.events[e.about]) if e.about in self.events else None]


class History(Evidence):
    def __init__(self, s: Session, row: WorldTimeline):
        world = World.model_validate(row.data)
        chapters = s.exec(
            select(Chapter)
            .where(Chapter.project_id == row.project_id)
            .options(
                load_only(Chapter.id, Chapter.number, Chapter.revision, Chapter.doc)  # type: ignore[arg-type]
            )
            .execution_options(populate_existing=True)
        ).all()
        self.numbers = {c.id: c.number for c in chapters}
        super().__init__(world, chronology.events_report(world, chronology.anchors(chapters)), row.perspectives)

    def append(self, item: Entry) -> dict:
        if item.id in self.entries or len(self.entries) >= 1000:
            raise HTTPException(409, "Duplicate record or history full.")
        if item.event not in self.valid:
            raise HTTPException(422, "Resolve the event date and prerequisites first.")
        e = self.events[item.event]
        if item.until and item.until <= end(e):
            raise HTTPException(422, "Recovery must follow the reaction.")
        if item.kind == "read" and (e.kind != "read" or e.actor != item.observer):
            raise HTTPException(422, "Require a read event for this recipient after delivery.")
        if item.kind == "observation" and e.kind in ("read", "delivery", "testimony"):
            raise HTTPException(422, "Record the original observation, reading or testimony separately.")
        active = self.state(e.id)
        if item.source:
            source = self.entries.get(item.source)
            if (
                not source
                or source.id not in active
                or source.kind not in ("observation", "bluff")
                or source.observer == item.observer
                or source.audience not in (None, item.observer)
                or e.kind != "testimony"
                or e.actor != source.observer
                or e.about != source.event
                or source.text != item.text
            ):
                raise HTTPException(422, "Match the witness, subject and exact statement to the testimony event.")
        if item.replaces:
            prior = self.entries.get(item.replaces)
            if not prior or prior.observer != item.observer or prior.id not in active:
                raise HTTPException(422, "Select an active record of this observer.")
            if item.kind == "recovery" and prior.kind != "stress":
                raise HTTPException(422, "Recovery must name an active stress response.")
            if item.kind in ("growth", "regression") and prior.kind not in (
                "trait",
                "behavior",
                "growth",
                "regression",
            ):
                raise HTTPException(422, "Lasting change needs an earlier trait or behavior.")
            if item.kind == "correction" and prior.kind not in (
                "belief",
                "assumption",
                "suspicion",
                "misinformation",
                "testimony",
                "observation",
                "read",
                "correction",
            ):
                raise HTTPException(422, "Corrections apply to knowledge and beliefs.")
        if item.dimension and any(
            edge(a) == edge(item)
            and key not in self.stale
            and (
                (a.event == e.id and key in active)
                or (not reached(e, self.events[a.event]) and not reached(self.events[a.event], e))
            )
            for key, a in self.entries.items()
        ):
            raise HTTPException(422, "Choose a distinct turning point or retract the earlier relationship first.")
        return {"entry": item.model_dump(), "anchor": self.anchor(e)}

    def state(self, event: str) -> dict[str, Entry]:
        if event not in self.valid:
            return {}
        at = self.events[event]
        available = {
            k: a for k, a in self.entries.items() if k not in self.stale and reached(self.events[a.event], at)
        }
        removed = {a.replaces for a in available.values() if a.replaces}
        result: dict[str, Entry] = {}
        edges: dict[tuple, Entry] = {}
        for key, a in available.items():
            if (
                key in removed
                or a.kind == "retraction"
                or (a.until and end(at) >= a.until)
                or (a.scene_only and a.event != event)
            ):
                continue
            if a.source and (a.source not in available or a.source in removed):
                continue
            if a.dimension:
                old = edges.get(edge(a))
                if not old or reached(self.events[old.event], self.events[a.event]):
                    edges[edge(a)] = a
            else:
                result[key] = a
        for a in edges.values():
            result[a.id] = a
        return result

    def cues(self, lens: Lens) -> list[dict]:
        cues = []
        for a in self.state(lens.event).values():
            if (
                a.observer != lens.speaker
                or not a.approved
                or a.audience not in (None, lens.listener)
                or a.setting not in (None, lens.setting)
                or a.layer == "hidden"
                or (a.layer == "public" and lens.setting != "public")
            ):
                continue
            cue = a.model_dump(
                include={"kind", "text", "confidence", "dimension", "layer", "score"}, exclude_none=True
            )
            if a.kind == "misinformation":
                # The author knows it is false. The observer does not.
                cue["kind"] = "belief"
            if a.source:
                cue.update(reported_by=self.entries[a.source].observer, trust=a.trust)
            cues.append(cue)
        return cues


def edge(a: Entry):
    return a.observer, a.audience, a.dimension, a.layer


def speaker_context(s: Session, ch: Chapter, lens: Lens):
    history = History(s, current(s, ch.project_id, lens))
    at = history.events.get(lens.event)
    if not at or at.id not in history.valid or at.chapter != ch.id or at.revision != ch.revision:
        raise HTTPException(409, "Select a current event anchored to this chapter.")
    cues = history.cues(lens)
    if len(cues) > 60:
        raise HTTPException(422, "Limit approved cues to 60 for this conversation.")
    return {"speaker": lens.speaker, "listener": lens.listener, "setting": lens.setting, "cues": cues}
