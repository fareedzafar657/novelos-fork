"""Paragraph three-way merge. Offsets always refer to the unmodified destination."""

from difflib import SequenceMatcher

from fastapi import HTTPException

from ..models import Chapter
from . import span_origins as origins
from . import writing_modes


def content(ch: Chapter) -> dict:
    return ch.model_dump(include={"text", "origins", "doc", "status", "revision"})


def blocks(data: dict) -> list[dict]:
    text = data["text"]
    if not text:
        return []
    nodes = (data.get("doc") or {}).get("content", [])
    parts = [writing_modes._block(n) for n in nodes] if nodes else text.split("\n\n")
    if "\n\n".join(parts) != text or (nodes and any(not p.strip() for p in parts)):
        raise HTTPException(409, "Normalize empty or unsupported rich blocks before merging this chapter.")
    rows = origins.spans(text, data.get("origins", {}))
    out = []
    start = 0
    for n, part in enumerate(parts):
        end = start + len(part)
        out.append(
            {
                "text": part,
                "node": nodes[n] if nodes else None,
                "spans": origins.cut(rows, start, end),
                "separator": origins.cut(rows, end, end + 2),
            }
        )
        start = end + 2
    return out


def combine(ch: Chapter, items: list[dict]) -> dict:
    text = "\n\n".join(p["text"] for p in items)
    spans = []
    nodes: list[dict] = []
    rich = any(p["node"] for p in items)
    offset = 0
    for n, item in enumerate(items):
        size = len(item["text"])
        spans.extend(origins.cut(item["spans"], 0, size, offset))
        offset += size
        if n + 1 < len(items):
            sep = item["separator"] or origins.single("\n\n", "unknown", "merge separator")["spans"]
            spans.extend(origins.cut(sep, 0, 2, offset))
            offset += 2
        if rich:
            nodes.extend([item["node"]] if item["node"] else writing_modes._paragraphs(item["text"]))
    keys = [(n.get("attrs") or {}).get("blockId") for n in nodes]
    keys = [k for k in keys if k]
    if len(keys) != len(set(keys)) or (rich and "\n\n".join(writing_modes._block(n) for n in nodes) != text):
        raise HTTPException(409, "Conflicting scene IDs or unsupported formatting. Resolve in the editor.")
    return {
        "text": text,
        "origins": {"spans": origins.merge(spans)},
        "doc": {**ch.doc, "type": "doc", "content": nodes} if rich else {},
        "status": "drafting" if text and ch.status == "planned" else ch.status,
    }


def signature(row: dict):
    return row["text"]


def diffs(base: list, other: list):
    # Keep a repeated line at its own scene when only its neighbor was edited.
    if len(base) == len(other):
        for n, (left, right) in enumerate(zip(base, other, strict=True)):
            if signature(left) != signature(right):
                yield n, n + 1, n, n + 1
        return
    matcher = SequenceMatcher(None, list(map(signature, base)), list(map(signature, other)), autojunk=False)
    for op, a, b, x, y in matcher.get_opcodes():
        if op == "equal":
            continue
        if b - a == y - x:
            for i in range(b - a):
                yield a + i, a + i + 1, x + i, x + i + 1
        else:
            yield a, b, x, y


def overlaps(a: int, b: int, i: int, j: int):
    if a == b and i == j:
        return a == i
    return a < j and i < b


def locate(a: int, b: int, changes: list):
    shift = 0
    for i, j, x, y in changes:
        if overlaps(a, b, i, j):
            return (x, y, True) if (i, j) == (a, b) else None
        if j <= a:
            shift += y - x - (j - i)
    return a + shift, b + shift, False


def text_of(items: list) -> str:
    return "\n\n".join(item["text"] for item in items)


def compare(base: dict, source: dict, ch: Chapter):
    old, branch, dest = blocks(base), blocks(source), blocks(content(ch))
    changed = list(diffs(old, dest))
    for a, b, x, y in diffs(old, branch):
        where = locate(a, b, changed)
        start, end, conflict = where or (0, len(dest), True)
        existing = dest[start:end]
        new = branch[x:y]
        if where and text_of(existing) == text_of(new):
            continue
        # Formatting edits and author reclassification are also independent work.
        if where and not conflict:
            conflict = any(
                left["node"] != r["node"] or left["spans"] != r["spans"]
                for left, r in zip(old[a:b], existing, strict=True)
            )
        yield (
            {
                "tag": f"prose/{ch.id}/{a}-{b}",
                "label": f"Chapter {ch.number}, paragraph {a + 1}",
                "chapter": ch.id,
                "number": ch.number,
                "start": start,
                "end": end,
                "base": text_of(old[a:b]),
                "source": text_of(new),
                "destination": text_of(existing),
                "conflict": conflict,
                "ambiguous": not where,
                "scenes": [
                    k for row in old[a:b] + new if (k := ((row["node"] or {}).get("attrs") or {}).get("blockId"))
                ],
            },
            new,
        )


def adapt(text: str, existing: list, source: str):
    replacement = blocks({"text": text, "origins": origins.single(text, "unknown", "merge adaptation:" + source)})
    if existing and existing[0]["node"]:
        node = writing_modes._paragraphs(replacement[0]["text"])[0]
        node["attrs"] = existing[0]["node"].get("attrs", {})
        replacement[0]["node"] = node
    return replacement


def patch(ch: Chapter, edits: list) -> dict:
    rows = blocks(content(ch))
    applied: list[tuple[int, int]] = []
    for item, new in sorted(edits, key=lambda e: e[0]["start"], reverse=True):
        a, b = item["start"], item["end"]
        if any(overlaps(a, b, i, j) or (a == i and (a == b or i == j)) for i, j in applied):
            raise HTTPException(409, "Two branches target the same passage. Select one or adapt it.")
        applied.append((a, b))
        rows[a:b] = new
    return combine(ch, rows)


def reverse(ch: Chapter, prior: dict, after: dict) -> dict:
    if ch.text == after["text"] and ch.doc == after["doc"] and ch.origins == after["origins"]:
        return {
            k: v for k, v in prior.items() if k != "revision" and (k != "status" or ch.status == after["status"])
        }
    changes = list(compare(after, prior, ch))
    if not changes or any(item["conflict"] for item, _ in changes):
        raise HTTPException(409, "Later work overlaps this merge. Resolve it before undoing the group.")
    return patch(ch, changes)
