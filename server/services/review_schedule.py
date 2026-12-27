"""Local, advisory manuscript checks. Only saved chapters enter the persistent report."""

import logging
import re
from collections import defaultdict
from typing import get_args

from fastapi import HTTPException
from sqlmodel import Session, col, select

from ..models import Chapter, CodexEntry, ContinuityExemption, PlotThread, VoiceLayer
from ..models.manuscript_review import Check, Request, Rule, Turn
from . import continuity, localization, span_origins
from . import profile_versions as voice
from .release_review import digest, norm

CHECKS = get_args(Check)
AUTO = ("realtime", "background", "scheduled")
LOG = logging.getLogger(__name__)


def defaults():
    return {key: Rule().model_dump() for key in CHECKS}


def signature(text: str):
    words = voice.TOKEN.findall(text.casefold())
    length = len(words)
    return {
        "words": length,
        "rhythm": round(length / max(1, len(re.findall(r"[.!?。！？]+", text))), 1),
        "formal": len(re.findall(r"\b(?:sir|madam|please|sensei|san|sama|lord|lady|captain)\b", text, re.I)),
        "direct": text.count("!") + text.count("?"),
        "humor": len(re.findall(r"\b(?:ha|haha|joke|kidding|funny)\b", text, re.I)),
        "emotion": len(re.findall(r"\b(?:love|hate|afraid|sorry|angry|scared|miss)\b", text, re.I)),
    }


def prose(key, text, level):
    threshold = (140, 90, 55)[level]
    if key == "pacing":
        for i, p in enumerate(voice.analyze.paragraphs(text), 1):
            if len(voice.TOKEN.findall(p)) >= threshold:
                yield f"Paragraph {i} runs at least {threshold} words. Check whether the beat needs a pause."
    if key == "emotion" and re.search(
        r"\b(?:sobbed|grieved|terrified|furious|wept)\b.{0,"
        + str((40, 100, 200)[level])
        + r"}\b(?:laughed|cheered|grinned|delighted)\b",
        text,
        re.S | re.I,
    ):
        yield "Abrupt emotional reversal. Is there a visible reason for the change?"
    if key == "dialogue":
        for line in voice.QUOTES.findall(text):
            if (
                re.search(r"\b(?:as you (?:already )?know|as we both know|let me remind you)\b", line, re.I)
                or len(voice.TOKEN.findall(line)) >= threshold
            ):
                yield "Check a speech for exposition the listener may already know."
                break


def powers(text, entries):
    for e in entries:
        allowed = e.facts.get("abilities")
        if e.kind != "character" or not isinstance(allowed, list):
            continue
        for found in re.finditer(
            r"(?<!\w)" + re.escape(e.name) + r"\s+(?:used|cast|unleashed)\s+([^.!?\n]{1,70})(?=[.!?\n]|$)",
            voice.QUOTES.sub(" ", text),
            re.I,
        ):
            if norm(found.group(1)) not in {norm(v) for v in allowed if isinstance(v, str)}:
                yield f"Check {e.name}'s technique against the approved ability list."


def style_chunks(ch, exceptions, cmd):
    """Omit intentional ranges even when reviewing a larger unit."""
    excluded = []
    for ex in exceptions:
        p = ex["passage"]
        if p["chapter"] != ch.id:
            continue
        unit, index = p["unit"], p["index"]
        if cmd.trigger == "scene":
            if unit != "scene" or index != cmd.scene - 1:
                continue
            bounds = (0, len(ch.text))
        else:
            bounds = voice.locate(ch, unit, index)
        if bounds and ex["mark"] == digest([ch.id, unit, index, ch.text[slice(*bounds)]]):
            excluded.append(bounds)
    start = 0
    for a, b in sorted(excluded):
        if start < a:
            yield ch.text[start:a], 1
        start = max(start, b)
    if start < len(ch.text):
        yield ch.text[start:], 1


class Snapshot:
    def __init__(self, s: Session, pid: str):
        self.s = s
        self.pid = pid

        def rows(model):
            return s.exec(select(model).where(model.project_id == pid).order_by(col(model.id))).all()

        self.chapters = sorted(rows(Chapter), key=lambda ch: ch.number)
        self.threads = rows(PlotThread)
        self.entries = rows(CodexEntry)
        self.skip = {r.finding_key for r in rows(ContinuityExemption)}
        self.layers = rows(VoiceLayer)
        self.language = localization.profile(s, "book/" + pid).manuscript.lower()
        self.fingerprint = digest(
            [
                [
                    [ch.id, ch.number, ch.revision, ch.pov, ch.text, ch.origins, ch.word_count]
                    for ch in self.chapters
                ],
                [v.model_dump(mode="json") for v in [*self.threads, *self.entries]],
                sorted(self.skip),
                [[v.id, v.revision] for v in self.layers],
                self.language,
            ]
        )

    def select(self, cmd: Request):
        if cmd.trigger not in ("scene", "chapter", "preview"):
            return self.chapters
        ch = next((c for c in self.chapters if c.id == cmd.chapter), None)
        if not ch or ch.revision != cmd.revision:
            raise HTTPException(409, "Refresh the chapter before review.")
        if cmd.trigger == "chapter":
            return [ch]
        if cmd.trigger == "preview":
            if not cmd.proposal.strip() or not 0 <= cmd.start <= cmd.end <= len(ch.text):
                raise HTTPException(422, "Select a valid proposal.")
            text = ch.text[: cmd.start] + cmd.proposal + ch.text[cmd.end :]
        else:
            bounds = voice.locate(ch, "scene", cmd.scene - 1)
            if not bounds:
                raise HTTPException(422, "Choose an existing scene.")
            text = ch.text[slice(*bounds)]
        return [ch.model_copy(update={"text": text, "word_count": max(1, len(text.split()))})]

    def dialogue(self, turns, level):
        records = []
        seen = {}
        errors = defaultdict(list)
        for data in turns:
            turn = Turn.model_validate(data)
            ch = next((c for c in self.chapters if c.id == turn.chapter), None)
            bounds = voice.locate(ch, "paragraph", turn.paragraph - 1) if ch else None
            if not ch or not bounds or ch.revision != turn.revision:
                raise ValueError("Stale line attribution")
            text = ch.text[slice(*bounds)]
            if turn.setting != "thought":
                text = " ".join(voice.QUOTES.findall(text)) or text
            row = {**data, "number": ch.number, **signature(text)}
            records.append(row)
            if turn.setting == "thought" or turn.intent:
                continue
            key = norm(text)
            if len(key.split()) >= (12, 7, 4)[level] and key in seen and seen[key] != turn.speaker:
                errors[ch.number].append(
                    f"Paragraph {turn.paragraph} repeats another speaker's wording. Check distinct voices."
                )
            seen[key] = turn.speaker
        for row in records:
            if row["baseline"] or row["intent"] or row["setting"] == "thought":
                continue
            for base in records:
                if (
                    not base["baseline"]
                    or base["intent"]
                    or any(row[k] != base[k] for k in ("speaker", "listener", "setting", "era"))
                ):
                    continue
                if (
                    abs(row["rhythm"] - base["rhythm"]) > (18, 10, 5)[level]
                    or abs(row["formal"] - base["formal"]) >= (3, 2, 1)[level]
                ):
                    errors[row["number"]].append(
                        f"Paragraph {row['paragraph']} differs in address or rhythm from this speaker's selected baseline for this listener and era."
                    )
                    break
        return records, errors

    def check(self, key, selected, rule, turns, cmd):
        level = ["low", "normal", "high"].index(rule["sensitivity"])
        notes = []
        skipped = []
        covered = []
        records = []
        omitted: dict[int, set[int]] = defaultdict(set)

        def flag(n, message):
            notes.append({"chapter": n, "message": message})

        if key == "continuity":
            proposed = {ch.id: ch for ch in selected} if cmd.trigger == "preview" else {}
            found = continuity.all_findings(
                self.s, self.pid, proposed=[proposed.get(c.id, c) for c in self.chapters]
            )
            for f in found:
                if (
                    f["key"] not in self.skip
                    and f["severity"] in ["critical", "warning", "info"][: level + 1]
                    and (not f["chapter"] or any(c.number == f["chapter"] for c in selected))
                ):
                    flag(f["chapter"], f["message"])
        if key == "dialogue" and cmd.trigger in ("scene", "preview"):
            # Saved annotations use chapter offsets. Only carry an exemption
            # into a temporary view when the whole paragraph survives intact.
            original = next(ch for ch in self.chapters if ch.id == cmd.chapter)
            local = selected[0]
            offset = 0
            if cmd.trigger == "scene":
                offset = span_origins.units(original.text)["scene"][cmd.scene - 1]["start"]
            paragraphs = span_origins.units(original.text)["paragraph"]
            local_rows = span_origins.units(local.text)["paragraph"]
            positions = {(r["start"], r["end"]): n for n, r in enumerate(local_rows, 1)}
            for turn in turns:
                if turn["chapter"] != original.id or not (turn["intent"] or turn["setting"] == "thought"):
                    continue
                if turn["revision"] != original.revision or turn["paragraph"] > len(paragraphs):
                    raise ValueError("Stale line attribution")
                row = paragraphs[turn["paragraph"] - 1]
                start, end = row["start"], row["end"]
                if cmd.trigger == "preview":
                    if start >= cmd.end:
                        start += len(cmd.proposal) - (cmd.end - cmd.start)
                        end += len(cmd.proposal) - (cmd.end - cmd.start)
                    elif end > cmd.start:
                        continue
                number = positions.get((start - offset, end - offset))
                if number:
                    omitted[local.number].add(number)
        elif key == "dialogue":
            records, errors = self.dialogue(turns, level)
            records = [r for r in records if any(ch.id == r["chapter"] for ch in selected)]
            for r in records:
                if r["intent"] or r["setting"] == "thought":
                    omitted[r["number"]].add(r["paragraph"])
            for ch in selected:
                for message in errors[ch.number]:
                    flag(ch.number, message)
        if key == "style":
            library = voice.Library(self.s, self.pid)
            verified = set()
        for ch in selected:
            n = ch.number
            if not ch.text.strip():
                skipped.append({"chapter": n, "reason": "Empty chapter"})
                continue
            if key == "style":
                matched = False
                for layer in self.layers:
                    cfg = layer.config["settings"]
                    if (
                        cfg["mode"] == "off"
                        or cfg["language"] != self.language
                        or not (
                            cfg["scope"] in ("project", "author")
                            or (cfg["scope"] == "narrator" and cfg["name"] == ch.pov)
                        )
                    ):
                        continue
                    if layer.id not in verified:
                        if library.analyze(layer.config)["fingerprint"] != layer.versions[-1]["fingerprint"]:
                            raise ValueError("Refresh the voice baseline")
                        verified.add(layer.id)
                    chunks = style_chunks(ch, layer.config["exceptions"], cmd)
                    result = voice.contrast(
                        layer.versions[-1],
                        {"language": self.language, **voice.measure(chunks, self.language)},
                        cfg["muted"],
                    )
                    if result["score"] is None:
                        continue
                    matched = True
                    if result["score"] < (55, 75, 90)[level]:
                        flag(
                            n,
                            f"{cfg['name']} similarity {result['score']}/100. Inspect the differences in Voice Lab.",
                        )
                if not matched:
                    skipped.append(
                        {"chapter": n, "reason": "No comparable baseline, sparse text or intentional exception"}
                    )
                    continue
            if key == "continuity":
                for msg in powers(ch.text, self.entries):
                    flag(n, msg)
            text = ch.text
            if omitted[n]:
                text = "\n\n".join(
                    text[u["start"] : u["end"]]
                    for i, u in enumerate(span_origins.units(text)["paragraph"], 1)
                    if i not in omitted[n]
                )
            for msg in prose(key, text, level):
                flag(n, msg)
            for thread in self.threads:
                if (
                    key == "setup"
                    and (thread.target_chapter or 1) == n
                    and thread.status != "dropped"
                    and (not thread.planted_chapter or thread.planted_chapter >= n + (1 - level))
                ):
                    flag(n, f"Check setup for {thread.name} before its target.")
                if (
                    key == "payoff"
                    and thread.status == "open"
                    and thread.target_chapter == n
                    and self.chapters[-1].number >= n + (1 - level)
                ):
                    flag(n, f"Payoff for {thread.name} is still open.")
            covered.append(n)
        return {"covered": covered, "skipped": skipped, "findings": notes, "turns": records, "failed": False}
