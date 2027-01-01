"""Recompute a parent-bound three-way merge before each atomic application or inverse."""

from copy import deepcopy
from dataclasses import dataclass, field

from fastapi import HTTPException
from pydantic import ValidationError
from sqlmodel import Session, col, select

from ..models import Chapter, MergeGroup, Project, StoryBranch, WorldTimeline
from ..models.base import now
from ..models.merges import Selection
from ..models.world_events import World
from . import book, branch_books, chronology, continuity, impact, retention, revisions
from . import merge_passages as prose
from .character_state import Evidence, edge
from .release_review import digest


def state(row: WorldTimeline):
    return {
        **impact.index(World.model_validate(row.data)),
        **{"perspectives/" + k: v for k, v in row.perspectives.items()},
    }


def unpack(items: dict):
    try:
        world = World.model_validate(
            {g: [v for k, v in items.items() if k.startswith(g + "/")] for g in impact.GROUPS}
        )
    except ValidationError:
        raise HTTPException(409, "The selection exceeds timeline limits or violates a record rule.") from None
    return world, {k.split("/", 1)[1]: v for k, v in items.items() if k.startswith("perspectives/")}


def rows(s: Session, pid: str, variant: str):
    chapters = s.exec(
        select(Chapter).where(Chapter.project_id == pid).order_by(col(Chapter.number)).with_for_update()
    ).all()
    timeline = s.exec(
        select(WorldTimeline)
        .where(WorldTimeline.project_id == pid, WorldTimeline.variant == variant)
        .with_for_update()
    ).first()
    return {c.id: c for c in chapters}, timeline


def normalized(value):
    if value and "chapter" in value:
        return {k: v for k, v in value.items() if k != "revision"}
    return value


def delta(left: dict, right: dict):
    return {
        k: [left.get(k), right.get(k)] for k in sorted(left.keys() | right.keys()) if left.get(k) != right.get(k)
    }


@dataclass
class Plan:
    project: Project
    chapters: dict
    timeline: WorldTimeline
    inputs: list
    options: list = field(default_factory=list)
    issues: list = field(default_factory=list)
    warnings: list = field(default_factory=list)
    manuscripts: dict = field(default_factory=dict)
    changes: dict = field(default_factory=dict)
    effects: list = field(default_factory=list)

    def result(self):
        return {
            "confirmation": digest([self.inputs, self.issues, self.warnings, self.changes, self.manuscripts]),
            "options": self.options,
            "issues": list(dict.fromkeys(self.issues)),
            "warnings": list(dict.fromkeys(self.warnings)),
            "effects": self.effects,
            "variant": self.timeline.variant,
            "changed": bool(self.manuscripts or self.changes),
        }

    def project_chapters(self):
        return [
            Chapter(**{**ch.model_dump(), **self.manuscripts[k][1]}) if k in self.manuscripts else ch
            for k, ch in self.chapters.items()
        ]

    def stage(self, ch: Chapter, values: dict):
        self.manuscripts[ch.id] = [
            prose.content(ch),
            {**values, "revision": ch.revision + 1, "word_count": book.word_count(values["text"])},
        ]

    def check(self, s: Session, items: dict, required: set, undo: bool = False):
        chapters = self.project_chapters()
        anchors = chronology.anchors(chapters)
        original = state(self.timeline)
        prior, history = unpack(original)
        # Only advance valid anchors in chapters this transaction revises.
        for k, value in items.items():
            if not k.startswith("events/"):
                continue
            cid = value.get("chapter")
            if cid in self.manuscripts and value["revision"] == self.chapters[cid].revision:
                value["revision"] += 1
        world, records = unpack(items)
        checks = chronology.events_report(world, anchors)
        evidence = Evidence(world, checks, records)
        for record in records.values():
            for anchor in record["anchor"]:
                if (
                    anchor
                    and anchor.get("chapter") in self.manuscripts
                    and anchor["revision"] == self.chapters[anchor["chapter"]].revision
                ):
                    anchor["revision"] += 1
        self.changes = delta(original, items)
        effects, _ = impact.compare(
            prior,
            world,
            history,
            [],
            anchors,
            current=records,
            frozen=chronology.anchors(list(self.chapters.values())),
        )
        problems = self.warnings if undo else self.issues
        lookup = {r["key"]: r for r in effects}
        for key in sorted(required):
            if key not in items:
                problems.append(f"Include {key} or exclude the passage that needs it.")
        for r in effects:
            key = r["key"]
            if key not in required and r["depth"] is None:
                continue
            after, before = r["after"], r["before"]
            self.effects.append(r)
            if r["removed"]:
                continue
            if after.get("status") in ("impossible", "uncertain") and (
                key in required or before.get("status") != after["status"] or key not in original
            ):
                problems.append(f"{key} is {after['status']}. Check its evidence and prerequisites.")
            if after.get("review") and (key in required or after.get("review") != before.get("review")):
                problems.append(f"{key} depends on disputed {', '.join(after['review'])}.")
            for name, check in after.get("checks", {}).items() if isinstance(after.get("checks"), dict) else []:
                if check["status"] in ("impossible", "uncertain"):
                    self.warnings.append(f"{key} / {name}: {check['reason']}")
        dependencies = impact.dependencies(world, records)
        for key in sorted(required):
            for dep in sorted(dependencies.get(key, ())):
                if dep not in items:
                    event = items.get(key, {})
                    if dep.split("/", 1)[1] not in event.get("alternatives", []):
                        problems.append(f"{key} needs {dep}.")
        for use in world.uses:
            key = "uses/" + use.id
            if key not in required or not use.training:
                continue
            training = lookup[key]["after"].get("checks", {}).get("training")
            if training and training["status"] != "possible":
                problems.append(f"{key} needs valid training events/{use.training} before use.")
        for k, a in evidence.entries.items():
            key = "perspectives/" + k
            if key not in required:
                continue
            if a.dimension and any(
                b.id != k and b.event == a.event and edge(b) == edge(a) for b in evidence.entries.values()
            ):
                problems.append(f"{key} conflicts with an existing relationship at this event.")
            if a.replaces and any(b.id != k and b.replaces == a.replaces for b in evidence.entries.values()):
                problems.append(f"{key} competes with another correction.")
        if self.manuscripts:
            existing = {f["key"] for f in continuity.continuity_findings(s, self.project.id, persist=False)}
            existing.update(continuity.exempt_keys(s, self.project.id))
            for f in continuity.all_findings(s, self.project.id, proposed=chapters):
                if f["key"] not in existing:
                    (problems if f["severity"] == "critical" else self.warnings).append(f["message"])


def prepare(s: Session, project: Project, selection: Selection):
    pid = project.id
    sources = []
    release = branch_books.pin(s, pid)
    for sid in sorted(selection.sources):
        branch = s.get(StoryBranch, sid, with_for_update=True)
        if not branch or branch.parent_id != pid:
            raise HTTPException(404, "Select a direct branch of this book.")
        # Membership updates also serialize on the project, including a first-ever pin.
        s.get(Project, sid, with_for_update=True)
        if branch.base["proposal"]["release_id"] != release or branch_books.pin(s, sid) != release:
            raise HTTPException(409, "Restore the common release before merging.")
        if retention.withdrawn(s, sid) and not retention.withdrawn(s, pid):
            raise HTTPException(403, "Protect the destination before importing protected material.")
        sources.append(branch)
    variant = sources[0].base["proposal"]["variant"]
    chapters, row = rows(s, pid, variant)
    if not row:
        if any(b.base["proposal"]["revision"] for b in sources):
            raise HTTPException(409, "The destination timeline was removed.")
        row = WorldTimeline(id="empty", project_id=pid, variant=variant, revision=0, data=sources[0].base["world"])
    plan = Plan(
        project, chapters, row, [selection.model_dump(), branch_books.snapshot(s, project), row.model_dump()]
    )
    current = state(row)
    items = deepcopy(current)
    selected = set(selection.selected)
    required: set[str] = set()
    edits: dict[str, list] = {}
    taken: set[str] = set()
    linked: list[tuple[str, dict]] = []
    for branch in sources:
        sid = branch.project_id
        frozen = branch.base
        if frozen["proposal"]["variant"] != variant:
            raise HTTPException(409, "Choose branches with the same destination timeline.")
        source_chapters, src = rows(s, sid, "main")
        if not src:
            raise HTTPException(409, "Missing branch timeline.")
        plan.inputs.append(
            [branch.confirmation, src.model_dump(), [prose.content(c) for c in source_chapters.values()]]
        )
        mapping = {v: k for k, v in frozen["map"].items()}
        world = World.model_validate(src.data).model_dump()
        records = deepcopy(src.perspectives)
        branch_books.reanchor(world, records, mapping)
        incoming = state(
            WorldTimeline(project_id=pid, variant=variant, revision=0, data=world, perspectives=records)
        )
        base = state(
            WorldTimeline(
                project_id=pid,
                variant=variant,
                revision=0,
                data=frozen["world"],
                perspectives=frozen["perspectives"],
            )
        )
        for tag, (old, new) in delta(base, incoming).items():
            dest = current.get(tag)
            if normalized(old) == normalized(new) or normalized(dest) == normalized(new):
                continue
            key = sid + ":" + tag
            conflict = normalized(dest) != normalized(old)
            plan.options.append(
                {
                    "key": key,
                    "label": tag,
                    "base": old,
                    "source": new,
                    "destination": dest,
                    "branch": sid,
                    "conflict": conflict,
                }
            )
            if key not in selected:
                continue
            if conflict or tag in taken:
                plan.issues.append(f"Resolve competing edits to {tag} before merging.")
                continue
            taken.add(tag)
            if new is None:
                items.pop(tag, None)
                continue
            required.add(tag)
            value = deepcopy(new)
            if tag.startswith("events/") and value.get("chapter"):
                cid = value["chapter"]
                source = source_chapters.get(frozen["map"].get(cid))
                if not source or cid not in chapters or source.revision != value["revision"]:
                    plan.issues.append(f"Repair the source chapter anchor for {tag}.")
                else:
                    value["revision"] = chapters[cid].revision
            if tag.startswith("perspectives/"):
                for anchor in value["anchor"]:
                    if anchor and anchor.get("chapter") in chapters:
                        cid = anchor["chapter"]
                        origin = source_chapters.get(frozen["map"].get(cid))
                        if origin and origin.revision == anchor["revision"]:
                            anchor["revision"] = chapters[cid].revision
                        else:
                            plan.issues.append(f"Recheck stale character evidence for {tag}.")
            items[tag] = value
        protected = retention.withdrawn(s, sid) or retention.withdrawn(s, pid)
        for old_ch in frozen["chapters"]:
            cid = old_ch["id"]
            child = source_chapters.get(frozen["map"][cid])
            if not child or cid not in chapters:
                plan.warnings.append(f"Chapter {old_ch['number']} no longer exists on both sides.")
                continue
            dest_ch = chapters[cid]
            if child.text == old_ch["text"]:
                continue
            for item, new_blocks in prose.compare(old_ch, prose.content(child), dest_ch):
                key = sid + ":" + item["tag"]
                related = {
                    k
                    for k, v in incoming.items()
                    if k.startswith("events/")
                    and v.get("chapter") == cid
                    and (not v.get("scene") or not item["scenes"] or v["scene"] in item["scenes"])
                }
                related.update(
                    k for k, v in incoming.items() if k.startswith("uses/") and "events/" + v["event"] in related
                )
                plan.options.append(
                    {
                        **item,
                        "key": key,
                        "branch": sid,
                        "needs": sorted(related),
                        "revision": dest_ch.revision,
                        "protected": protected,
                        "length": len(dest_ch.text),
                    }
                )
                if key not in selected:
                    continue
                required.update(related)
                linked.extend((tag, incoming[tag]) for tag in sorted(related))
                if item["ambiguous"] or (item["conflict"] and key not in selection.adaptations):
                    plan.issues.append(f"{item['label']} overlaps a later edit. Adapt or exclude it.")
                    continue
                if key in selection.adaptations:
                    new_blocks = prose.adapt(
                        selection.adaptations[key],
                        prose.blocks(prose.content(dest_ch))[item["start"] : item["end"]],
                        key,
                    )
                edits.setdefault(cid, []).append((item, new_blocks))
        if set(source_chapters) - mapping.keys():
            plan.warnings.append("New chapters have no common base. Only shared chapters can be merged.")
    for tag, expected in linked:
        if tag in items and normalized(items[tag]) != normalized(expected):
            plan.issues.append(f"{tag} differs from the selected passage. Align its branch and destination.")
    if set(selection.adaptations) - {o["key"] for o in plan.options if "chapter" in o}:
        raise HTTPException(422, "Adaptations apply only to prose.")
    if selected - {o["key"] for o in plan.options}:
        raise HTTPException(409, "Selection changed. Reload the comparison.")
    for cid, patches in edits.items():
        plan.stage(chapters[cid], prose.patch(chapters[cid], patches))
    plan.check(s, items, required)
    return plan


def inverse(s: Session, project: Project, group: MergeGroup):
    if group.undone:
        raise HTTPException(409, "Already undone.")
    receipt = group.data
    if branch_books.pin(s, project.id) != receipt["release"]:
        raise HTTPException(409, "Restore the release used by this merge first.")
    chapters, row = rows(s, project.id, receipt["variant"])
    if not row:
        if receipt["changes"]:
            raise HTTPException(409, "Destination timeline unavailable.")
        row = WorldTimeline(id="empty", project_id=project.id, variant=receipt["variant"], revision=0, data={})
    plan = Plan(project, chapters, row, [group.id, branch_books.snapshot(s, project), row.model_dump()])
    for cid, (before, after) in receipt["manuscripts"].items():
        ch = chapters.get(cid)
        if not ch:
            raise HTTPException(409, "A merged chapter was removed.")
        plan.stage(ch, prose.reverse(ch, before, after))
    items = deepcopy(state(row))
    for key, (before, after) in receipt["changes"].items():
        if items.get(key) != after:
            raise HTTPException(409, f"Later work changed {key}. Resolve the overlap before undo.")
        if before is None:
            items.pop(key, None)
        else:
            restored = deepcopy(before)
            for e in restored.get("anchor", [restored]):
                if e and e.get("chapter") in plan.manuscripts:
                    cid = e["chapter"]
                    if e["revision"] == receipt["manuscripts"][cid][0]["revision"]:
                        e["revision"] = chapters[cid].revision
            items[key] = restored
    plan.check(s, items, set(), undo=True)
    return plan


def write(s: Session, plan: Plan, token: str, group: MergeGroup | None = None):
    preview = plan.result()
    if preview["confirmation"] != token:
        raise HTTPException(409, "The comparison changed. Preview again.")
    if plan.issues or not preview["changed"]:
        raise HTTPException(409, "Choose changes and resolve outstanding prerequisites first.")
    row = plan.timeline
    if group is None:
        group = MergeGroup(
            project_id=plan.project.id,
            confirmation=token,
            data={
                "variant": row.variant,
                "release": branch_books.pin(s, plan.project.id),
                "created_timeline": not row.revision and bool(plan.changes),
                "selection": plan.inputs[0],
                "changes": plan.changes,
                "manuscripts": plan.manuscripts,
            },
        )
        action = "merge"
    else:
        group.undone = True
        action = "undo"
    s.add(group)
    for cid, (_, values) in plan.manuscripts.items():
        ch = plan.chapters[cid]
        if not revisions.claim(s, ch, revision=ch.revision, number=ch.number, token=token):
            raise HTTPException(409, "Chapter changed. Review the merge again.")
        book.snapshot(s, ch, note=f"Before {action} {group.id}")
        retention.preserve_scenes(s, ch, values["text"])
        for key, value in values.items():
            setattr(ch, key, value)
        book.snapshot(s, ch, kind="revision", note=f"After {action} {group.id}")
        s.add(ch)
    if plan.changes:
        items = state(row)
        for key, (_, new) in plan.changes.items():
            if new is None:
                items.pop(key, None)
            else:
                items[key] = new
        world, records = unpack(items)
        if not row.revision:
            row = WorldTimeline(project_id=plan.project.id, variant=row.variant, revision=0)
        row.data = world.model_dump()
        row.revision += 1
        if records != row.perspectives:
            row.perspectives = records
            row.perspective_revision += 1
        if (
            action == "undo"
            and group.data.get("created_timeline")
            and row.revision == 2
            and not records
            and row.perspective_revision <= 2
        ):
            s.delete(row)
        else:
            s.add(row)
    plan.project.updated_at = now()
    s.add(plan.project)
    return group.id
