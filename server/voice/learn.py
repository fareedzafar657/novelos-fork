"""Voice learning: deterministic traits plus one LLM pass for signature moves and the style guide."""

from __future__ import annotations

import json
import re

from sqlmodel import Session, select

from .. import events, llm
from ..db import session_scope
from ..models import Chapter, VoiceProfile, VoiceSample
from ..models.base import now
from ..services import span_origins
from .analyze import compute_traits

MAX_PROMPT_CHARS = 24_000

SYSTEM = """You are the Style Curator for a novelist. You study the author's own writing and
describe their voice so other models can write like them. Reply with JSON only:
{"signature_moves": [{"example": "<verbatim quote from the samples, at most 25 words>", "note": "<plain-language note on what the move does>"}],
 "never": ["<thing this author avoids>"],
 "style_guide": "<150-250 word directive written to a model, imperative voice, e.g. 'Write in close third... end paragraphs on short falling sentences...'>"}
Give 3 to 6 signature moves. Quotes must be copied exactly from the samples."""


def training_set(session: Session, project_id: str) -> tuple[str, int, dict]:
    samples = session.exec(select(VoiceSample).where(VoiceSample.project_id == project_id)).all()
    sources = {}
    passages = []
    for sample in samples:
        if not sample.source.startswith("chapter:"):
            sources["sample/" + sample.id] = span_origins.digest(sample.text)
            passages.append(sample.text)
            continue
        # Never resolve an old chapter number to a different chapter after a reorder.
        ch = session.get(Chapter, sample.chapter_key) if sample.chapter_key else None
        if ch and ch.project_id == project_id and ch.id not in sources:
            text, fingerprint = span_origins.eligible(ch)
            if text.strip():
                passages.append(text)
                sources[ch.id] = fingerprint
                sources["sample/" + sample.id] = span_origins.digest(sample.text)
    return "\n\n".join(passages), len(passages), sources


def combined_text(session: Session, project_id: str) -> tuple[str, int]:
    text, count, _ = training_set(session, project_id)
    return text, count


def get_or_create_profile(session: Session, project_id: str) -> VoiceProfile:
    prof = session.exec(select(VoiceProfile).where(VoiceProfile.project_id == project_id)).first()
    if not prof:
        prof = VoiceProfile(project_id=project_id)
    return prof


def _parse(text: str) -> dict:
    m = re.search(r"\{[\s\S]*\}", text or "")
    if not m:
        return {}
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return {}
    return data if isinstance(data, dict) else {}


def _clean_moves(moves: object, source: str) -> list[dict]:
    out = []
    for mv in moves if isinstance(moves, list) else []:
        if not isinstance(mv, dict):
            continue
        ex = " ".join(str(mv.get("example", "")).split())
        words = ex.split()
        if len(words) > 25:
            ex = " ".join(words[:25]) + "..."
        if ex:
            out.append({"example": ex, "note": str(mv.get("note", "")).strip(),
                        "verbatim": ex.rstrip(".") in " ".join(source.split())})
    return out[:6]


def _brief(traits: dict) -> str:
    keep = {k: v for k, v in traits.items() if k not in ("openers",)}
    return json.dumps(keep, ensure_ascii=False)


def learn(project_id: str, run_id: str = "inline") -> dict:
    """Recompute the VoiceProfile for a project. Runs inside a job."""
    with session_scope() as s:
        text, n, sources = training_set(s, project_id)
        if not text.strip():
            raise ValueError("Add at least one writing sample first.")
        traits = compute_traits(text)
        user = (f"Measured traits:\n{_brief(traits)}\n\nAuthor samples:\n\"\"\"\n"
                f"{text[:MAX_PROMPT_CHARS]}\n\"\"\"")
        reply, _route, model = llm.complete(s, SYSTEM, user, max_tokens=2000)
        data = _parse(reply)

        prof = get_or_create_profile(s, project_id)
        prof.origin_sources = sources
        prof.traits = traits
        prof.signature_moves = _clean_moves(data.get("signature_moves"), text)
        never = data.get("never")
        prof.never = [str(x).strip() for x in never if str(x).strip()] if isinstance(never, list) else []
        prof.style_guide = str(data.get("style_guide", "")).strip()
        prof.words_analyzed = traits["words"]
        prof.updated_at = now()
        s.add(prof)
        s.flush()
        out = {"profile_id": prof.id, "words_analyzed": prof.words_analyzed, "samples": n, "model": model}
    events.publish(project_id, "voice.updated", {"words_analyzed": out["words_analyzed"]})
    return out
