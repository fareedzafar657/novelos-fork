"""Origin spans are half-open Unicode offsets into the canonical chapter, including whitespace."""

import hashlib
import json
import re
from difflib import SequenceMatcher

from fastapi import HTTPException
from sqlmodel import Session, select

from ..models import Chapter, ChapterVersion, VoiceProfile, VoiceSample
from ..models.authorship import Classification, Edit
from . import book, revisions

WEIGHTS = {"human": 1.0, "ai-assisted": .25, "ai-generated": 0., "mixed": 0., "external": 0., "unknown": 0.}
EXCLUDED = {"external", "unknown"}


def digest(text: str) -> str:
    return hashlib.sha256(text.encode()).hexdigest()


def label(origin: str, source: str = "", weight: float | None = None, eligible: bool | None = None) -> dict:
    value = WEIGHTS[origin] if weight is None else weight
    allowed = origin not in EXCLUDED and (value > 0 if eligible is None else eligible)
    return {"origin": origin, "source": source, "weight": 0. if origin in EXCLUDED else value, "eligible": allowed}


def single(text: str, origin: str, source: str = "") -> dict:
    return {"spans": [{"start": 0, "end": len(text), **label(origin, source)}] if text else []}


def spans(text: str, data: dict) -> list[dict]:
    """Legacy or malformed coverage must never become a writing sample by default."""
    rows = data.get("spans", []) if isinstance(data, dict) else []
    pos = 0
    if isinstance(rows, list):
        for row in rows:
            if (not isinstance(row, dict) or row.get("start") != pos or type(row.get("end")) is not int
                    or row["end"] <= pos or not isinstance(row.get("origin"), str) or row["origin"] not in WEIGHTS
                    or type(row.get("weight")) not in (float, int) or not 0 <= row["weight"] <= 1
                    or type(row.get("eligible")) is not bool or not isinstance(row.get("source"), str)):
                break
            pos = row["end"]
        else:
            if pos == len(text):
                return rows
    return single(text, "unknown")["spans"]


def cut(rows: list[dict], start: int, end: int, dest: int = 0) -> list[dict]:
    return [{**r, "start": dest + max(r["start"], start) - start, "end": dest + min(r["end"], end) - start}
            for r in rows if max(r["start"], start) < min(r["end"], end)]


def merge(rows: list[dict]) -> list[dict]:
    out: list[dict] = []
    for row in rows:
        if out and all(out[-1][k] == row[k] for k in ("origin", "weight", "eligible", "source")):
            out[-1]["end"] = row["end"]
        else:
            out.append(dict(row))
    return out


def splice(rows: list[dict], start: int, end: int, size: int, meta: dict) -> list[dict]:
    middle = [{"start": start, "end": start + size, **meta}] if size else []
    return merge(cut(rows, 0, start) + middle + cut(rows, end, rows[-1]["end"] if rows else 0, start + size))


def replace(ch: Chapter, start: int, end: int, inserted: str, kind: str, source: str) -> dict:
    return {"spans": splice(spans(ch.text, ch.origins), start, end, len(inserted), label(kind, source))}


def changed(ch: Chapter, text: str, kind: str = "human", source: str = "edit") -> dict:
    """Fallback for non-editor clients, bulk replacement and agent revisions."""
    old = spans(ch.text, ch.origins)
    # Match common boundaries first. SequenceMatcher skips frequent tokens in long,
    # repetitive manuscripts, which could otherwise reclassify an unchanged suffix.
    left = 0
    limit = min(len(text), len(ch.text))
    while left < limit and ch.text[left] == text[left]:
        left += 1
    tail = 0
    while tail < limit - left and ch.text[-tail - 1] == text[-tail - 1]:
        tail += 1
    result = cut(old, 0, left)
    matcher = SequenceMatcher(None, ch.text[left:len(ch.text) - tail], text[left:len(text) - tail])
    for op, a, b, i, j in matcher.get_opcodes():
        a, b, i, j = a + left, b + left, i + left, j + left
        if op == "equal":
            result.extend(cut(old, a, b, i))
        elif i < j:
            result.append({"start": i, "end": j, **label(kind, source)})
    result.extend(cut(old, len(ch.text) - tail, len(ch.text), len(text) - tail))
    return {"spans": merge(result)}


def transactions(ch: Chapter, text: str, edits: list[Edit]) -> dict:
    if not edits:
        return changed(ch, text)
    current = ch.text
    rows = spans(current, ch.origins)
    history = list(ch.origins.get("history", []))
    for edit in edits:
        a, b = edit.start, edit.end
        if not a <= b <= len(current):
            raise HTTPException(409, "Editor positions changed. Reload this chapter.")
        updated = current[:a] + edit.insert + current[b:]
        restored = None
        if edit.kind == "history":
            fingerprint = digest(updated)
            restored = next((item for item in reversed(history) if item["digest"] == fingerprint), None)
        if len(rows) <= 512:
            history = [*history[-23:], {"digest": digest(current), "spans": rows}]
        if restored:
            rows = spans(updated, restored)
        else:
            meta = label("unknown" if edit.kind != "typing" else "human", edit.kind)
            rows = splice(rows, a, b, len(edit.insert), meta)
        current = updated
    if current != text:
        raise HTTPException(409, "Editor changes do not match the submitted manuscript.")
    return {"spans": rows, "history": history}


def units(text: str) -> dict:
    def split(pattern: str) -> list[dict]:
        bounds = []
        start = 0
        for match in re.finditer(pattern, text):
            if text[start:match.start()].strip():
                bounds.append({"start": start, "end": match.start()})
            start = match.end()
        if text[start:].strip():
            bounds.append({"start": start, "end": len(text)})
        return bounds

    return {"paragraph": split(r"\n{2,}"), "scene": split(r"(?m)^[ \t]*(?:\*[ \t]*\*[ \t]*\*|---+)[ \t]*\r?$")}


def weight(row: dict) -> float:
    return row["weight"] if row["eligible"] and row["origin"] not in EXCLUDED else 0.


def report(ch: Chapter) -> dict:
    rows = spans(ch.text, ch.origins)
    totals = dict.fromkeys(WEIGHTS, 0.)
    index = 0
    weighted = 0.
    for word in book.word_matches(ch.text):
        while rows[index]["end"] <= word.start():
            index += 1
        i = index
        while i < len(rows) and rows[i]["start"] < word.end():
            r = rows[i]
            fraction = (min(word.end(), r["end"]) - max(word.start(), r["start"])) / len(word.group())
            totals[r["origin"]] += fraction
            weighted += fraction * weight(r)
            i += 1
    return {"spans": rows, "words": totals, "weighted": round(weighted, 4), **units(ch.text)}


def classify(s: Session, pid: str, chapter: Chapter, body: Classification) -> list[Chapter]:
    targets = list(s.exec(select(Chapter).where(Chapter.project_id == pid).order_by(Chapter.id)).all()
                   ) if body.scope == "manuscript" else [chapter]
    if body.revisions != {ch.id: ch.revision for ch in targets}:
        raise HTTPException(409, "Manuscript changed. Review the selected scope again.")
    if body.origin in EXCLUDED and (body.eligible or body.weight):
        raise HTTPException(422, "Unknown and external material cannot train a personal voice.")
    for ch in targets:
        a, b = 0, len(ch.text)
        if body.scope in ("scene", "paragraph"):
            parts = units(ch.text)[body.scope]
            if body.index >= len(parts):
                raise HTTPException(422, "Select an existing passage.")
            a, b = parts[body.index]["start"], parts[body.index]["end"]
        if not revisions.claim(s, ch, revision=ch.revision, number=ch.number):
            raise HTTPException(409, "Chapter changed. Review it again.")
        book.snapshot(s, ch, note="Before authorship classification")
        meta = label(body.origin, "classified", body.weight, body.eligible)
        ch.origins = {"spans": splice(spans(ch.text, ch.origins), a, b, b-a, meta)}
    from .profile_versions import refresh

    s.flush()
    refresh(s, pid, "Authorship changed")
    s.commit()
    return targets


def eligible(ch: Chapter) -> tuple[str, str]:
    rows = spans(ch.text, ch.origins)
    parts = [(r["origin"], weight(r), ch.text[r["start"]:r["end"]]) for r in rows if weight(r)]
    chunks: list[str] = []
    end = -1
    for row in rows:
        if weight(row):
            if chunks and row["start"] != end:
                chunks.append("\n\n")
            chunks.append(ch.text[row["start"]:row["end"]])
            end = row["end"]
    return "".join(chunks), digest(json.dumps(parts))


def stale(s: Session, profile: VoiceProfile) -> bool:
    for key, fingerprint in profile.origin_sources.items():
        if key.startswith("sample/"):
            sample = s.get(VoiceSample, key[7:])
            if not sample or sample.project_id != profile.project_id or digest(sample.text) != fingerprint:
                return True
            continue
        ch = s.get(Chapter, key)
        if not ch or ch.project_id != profile.project_id or eligible(ch)[1] != fingerprint:
            return True
    return False


def undo(ch: Chapter, receipt: str, s: Session) -> tuple[str, dict, int, int, str]:
    rows = spans(ch.text, ch.origins)
    hits = [row for row in rows if row["source"] == receipt]
    parts = receipt.split(":")
    if (len(parts) != 5 or parts[0] != "proposal" or len(hits) != 1
            or not parts[2].isdecimal() or not parts[3].isdecimal()):
        raise HTTPException(409, "This edit has changed or was already undone.")
    _, key, left, right, fingerprint = parts
    before = s.get(ChapterVersion, key)
    a, b = hits[0]["start"], hits[0]["end"]
    if not before or before.chapter_id != ch.id or digest(ch.text[a:b]) != fingerprint:
        raise HTTPException(409, "This passage has changed. Review chapter history.")
    i, j = int(left), int(right)
    if not 0 <= i <= j <= len(before.text):
        raise HTTPException(409, "Invalid snapshot range.")
    original = before.text[i:j]
    restored = cut(spans(before.text, before.origins), i, j, a)
    updated = ch.text[:a] + original + ch.text[b:]
    data = {"spans": merge(cut(rows, 0, a) + restored + cut(rows, b, len(ch.text), a + len(original)))}
    return updated, data, a, b, original
