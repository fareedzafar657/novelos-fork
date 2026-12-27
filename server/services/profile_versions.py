"""Deterministic local voice analysis. Version inputs are IDs, weights and hashes, never excerpts."""

import re
from collections import Counter
from collections.abc import Iterable

from fastapi import HTTPException
from sqlmodel import Session, col, select

from ..models import Chapter, VoiceLayer, VoiceSample
from ..models.base import now
from ..models.voice_profiles import Passage, Settings
from ..voice import analyze
from . import localization, span_origins
from .release_review import digest

# These are practical display thresholds, not statistical confidence intervals.
MIN_UNITS = 200
METRICS = {
    "rhythm": ("Mean sentence length", 8, "Try splitting a long sentence.", "Try joining related beats."),
    "diction": (
        "Mean token length",
        2,
        "Consider a shorter, concrete word.",
        "Check if the simpler wording fits.",
    ),
    "dialogue": ("Quoted paragraphs (%)", 40, "Try one beat of narration.", "Consider letting a character speak."),
    "viewpoint": (
        "First-person narration cues (%)",
        6,
        "Check for a shift into first person.",
        "Check the narrator's distance.",
    ),
}
QUOTES = re.compile(r'"[^"]*"|“[^”]*”|「[^」]*」|『[^』]*』|«[^»]*»')
TOKEN = re.compile(r"[^\W_]+(?:['’][^\W_]+)*", re.UNICODE)
CJK = re.compile(r"[\u3040-\u30ff\u3400-\u9fff]|[a-zA-Z0-9]+")
FIRST = {
    "en": analyze.FIRST,
    "es": {"yo", "mi", "me", "nosotros", "nosotras"},
    "fr": {"je", "moi", "nous", "mon", "ma"},
    "de": {"ich", "mein", "meine", "wir", "uns"},
}


def measure(chunks: Iterable[tuple[str, float]], language: str):
    lang = language.split("-")[0].lower()
    segmented = lang in {"ja", "zh"}
    pattern = CJK if segmented else TOKEN
    total = letters = sentences = paragraphs = spoken = first = narration = 0.0
    raw = 0
    for text, weight in chunks:
        if weight <= 0:
            continue
        for para in analyze.paragraphs(text):
            words = pattern.findall(para)
            if not words:
                continue
            raw += len(words)
            total += len(words) * weight
            letters += sum(map(len, words)) * weight
            paragraphs += weight
            spoken += bool(QUOTES.search(para)) * weight
            parts = re.split(r"[.!?…。！？؟।]+", para)
            sentences += max(1, sum(bool(pattern.search(p)) for p in parts)) * weight
            if lang in FIRST:
                tokens = pattern.findall(QUOTES.sub(" ", para).casefold())
                narration += len(tokens) * weight
                first += sum(t in FIRST[lang] for t in tokens) * weight
    return {
        "units": raw,
        "weighted": round(total, 3),
        "unit": "characters" if segmented else "tokens",
        "confidence": "empty" if not total else "sparse" if total < MIN_UNITS else "descriptive",
        "metrics": {
            "diction": round(letters / total, 2) if total and not segmented else None,
            "rhythm": round(total / sentences, 2) if sentences else None,
            "dialogue": round(100 * spoken / paragraphs, 2) if paragraphs else None,
            "viewpoint": round(100 * first / narration, 2) if narration else None,
        },
    }


def contrast(reference: dict, target: dict, muted: list, enabled: bool = True):
    comparable = reference["language"] == target["language"]
    enough = all(r["confidence"] == "descriptive" for r in (reference, target))
    rows = []
    gaps = []
    for k, (label, scale, high, low) in METRICS.items():
        a, b = reference["metrics"][k], target["metrics"][k]
        gap = None if not comparable or a is None or b is None else round(b - a, 2)
        advice = ""
        if enabled and k not in muted and enough and gap is not None:
            gaps.append(min(1, abs(gap) / scale))
            if abs(gap) >= scale / 3:
                advice = high if gap > 0 else low
        rows.append({"axis": k, "label": label, "base": a, "target": b, "difference": gap, "advice": advice})
    return {
        "rows": rows,
        "score": round(100 * (1 - sum(gaps) / len(gaps))) if gaps else None,
        "reason": "Different languages. Compare descriptions only."
        if not comparable
        else "Advice disabled or an intentional exception applies."
        if not enabled
        else f"Need {MIN_UNITS} weighted units on both sides."
        if not enough
        else "Descriptive similarity across available, enabled measures."
        if gaps
        else "No enabled measures.",
    }


def locate(ch: Chapter, unit: str, index: int):
    if unit == "chapter":
        return (0, len(ch.text)) if index == 0 else None
    units = span_origins.units(ch.text)[unit]
    if index >= len(units):
        return None
    return units[index]["start"], units[index]["end"]


def extract(ch: Chapter, bounds: tuple[int, int], factor: float = 1.0, automatic: bool = False):
    chunks: list[tuple[str, float]] = []
    weights: Counter = Counter()
    last = -1
    for r in span_origins.spans(ch.text, ch.origins):
        start, end = max(bounds[0], r["start"]), min(bounds[1], r["end"])
        if end <= start:
            continue
        w = span_origins.weight(r) * factor
        if r["origin"] in span_origins.EXCLUDED or (automatic and r["origin"] != "human"):
            w = 0.0
        weights[f"{r['origin']} × {w:.3g}"] += end - start
        if w:
            text = ch.text[start:end]
            if last == start and chunks[-1][1] == w:
                text = chunks.pop()[0] + text
            chunks.append((text, w))
            last = end
    return chunks, dict(weights)


class Library:
    def __init__(self, s: Session, pid: str):
        self.chapters = {
            c.id: c for c in s.exec(select(Chapter).where(Chapter.project_id == pid).order_by(col(Chapter.number)))
        }
        self.samples = {v.id: v for v in s.exec(select(VoiceSample).where(VoiceSample.project_id == pid))}
        self.language = localization.profile(s, "book/" + pid).manuscript.lower()

    def resolve(self, p: Passage):
        ch = self.chapters.get(p.chapter)
        if not ch or ch.revision != p.revision:
            raise HTTPException(409, "Chapter changed or unavailable. Select the current passage.")
        bounds = locate(ch, p.unit, p.index)
        if not bounds:
            raise HTTPException(422, "Select a saved passage.")
        return ch, bounds

    def bind(self, settings: Settings):
        result = {}
        ranges: dict[str, list[tuple[int, int]]] = {}
        seen = set()
        for n, ex in enumerate(settings.examples):
            if ex.sample:
                sample = self.samples.get(ex.sample)
                if not sample or ex.sample in seen:
                    raise HTTPException(422, "Select a distinct Voice Lab sample from this book.")
                seen.add(ex.sample)
                if not sample.source.startswith("chapter:"):
                    continue
                ch = self.chapters.get(sample.chapter_key)
                if not ch:
                    raise HTTPException(409, "Chapter sample is no longer available.")
                bounds = (0, len(ch.text))
            elif ex.passage:
                ch, bounds = self.resolve(ex.passage)
                if ex.passage.unit != "chapter":
                    result[str(n)] = digest(ch.text[slice(*bounds)])
            else:
                continue
            if any(a < bounds[1] and bounds[0] < b for a, b in ranges.setdefault(ch.id, [])):
                raise HTTPException(422, "A passage cannot contribute twice.")
            ranges[ch.id].append(bounds)
        return result

    def analyze(self, config: dict):
        spec = Settings.model_validate(config["settings"])
        contributions = []
        chunks = []
        hashes = []

        def add(key, weight, parts, weights, reason=""):
            chunks.extend(parts)
            item = measure(parts, spec.language)
            contributions.append(
                {"key": key, "weight": weight, "weights": weights, "weighted": item["weighted"], "reason": reason}
            )
            hashes.append(digest([key, parts, weights, reason]))

        if spec.automatic and spec.language == self.language:
            for chapter in self.chapters.values():
                if spec.scope == "narrator" and chapter.pov.strip() != spec.name:
                    continue
                parts, weights = extract(chapter, (0, len(chapter.text)), automatic=True)
                add(chapter.id, 1, parts, weights)
        for n, ex in enumerate(spec.examples):
            sample = self.samples.get(ex.sample or "")
            if ex.sample and not sample:
                add(ex.sample, ex.weight, [], {}, "Removed sample")
                continue
            if sample and not sample.source.startswith("chapter:"):
                add(sample.id, ex.weight, [(sample.text, ex.weight)], {"Author supplied": len(sample.text)})
                continue
            passage = ex.passage
            key = passage.chapter if passage else sample.chapter_key if sample else ""
            ch = self.chapters.get(key)
            bounds = (
                locate(ch, passage.unit, passage.index) if passage and ch else (0, len(ch.text)) if ch else None
            )
            if (
                not ch
                or not bounds
                or (str(n) in config["bindings"] and digest(ch.text[slice(*bounds)]) != config["bindings"][str(n)])
            ):
                add(key, ex.weight, [], {}, "Passage changed. Select again.")
                continue
            parts, weights = extract(ch, bounds, ex.weight)
            add(ex.sample or key, ex.weight, parts, weights)
        return {
            "language": spec.language,
            **measure(chunks, spec.language),
            "samples": contributions,
            "fingerprint": digest(hashes),
        }


def advance(layer: VoiceLayer, library: Library, reason: str, force: bool = False):
    data = library.analyze(layer.config)
    if not force and layer.versions and layer.versions[-1]["fingerprint"] == data["fingerprint"]:
        return False
    layer.revision += 1
    layer.versions = [
        *layer.versions,
        {
            **data,
            "revision": layer.revision,
            "at": now().isoformat(),
            "reason": reason,
            "settings": layer.config["settings"],
            "exceptions": layer.config["exceptions"],
        },
    ]
    return True


def refresh(s: Session, pid: str, reason: str):
    layers = s.exec(
        select(VoiceLayer).where(VoiceLayer.project_id == pid).order_by(col(VoiceLayer.id)).with_for_update()
    ).all()
    if not layers:
        return
    library = Library(s, pid)
    for row in layers:
        if advance(row, library, reason):
            s.add(row)


def guidance(s: Session, pid: str, *, narrator: str = "", speaker: str = "", listener: str = ""):
    rows = s.exec(select(VoiceLayer).where(VoiceLayer.project_id == pid)).all()
    if not rows:
        return ""
    language = localization.profile(s, "book/" + pid).manuscript.lower()
    applicable = []
    for row in rows:
        cfg = Settings.model_validate(row.config["settings"])
        if cfg.language != language or cfg.mode != "guide":
            continue
        if speaker:
            if cfg.scope != "character" or cfg.name != speaker or cfg.listener not in ("", listener):
                continue
        elif cfg.scope not in ("project", "author") and not (cfg.scope == "narrator" and cfg.name == narrator):
            continue
        applicable.append(
            (["author", "project", "narrator", "character"].index(cfg.scope), bool(cfg.listener), cfg.instruction)
        )
    return "\n".join(v for _, _, v in sorted(applicable))[:1800]
