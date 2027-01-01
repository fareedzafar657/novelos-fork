"""Deterministic probes. Human preferences stay out of accuracy counts."""

from server.models import CodexEntry
from server.services.review_schedule import powers, prose, signature


def run(meter):
    hero = CodexEntry(project_id="fixture", kind="character", name="Kai", facts={"abilities": ["Mist"]})
    rows = [
        ["W1 proposed power", bool(list(powers("Kai used Thunder.", [hero])))],
        ["W1 after rejection", not list(powers("Kai used Mist.", [hero]))],
        ["Possible bluff", not list(powers('"Kai used Thunder."', [hero]))],
        ["Exposition", bool(list(prose("dialogue", '"As you know, it is late."', 1)))],
        ["Emotional reversal", bool(list(prose("emotion", "He wept. He laughed.", 1)))],
        ["Address", signature("Yes, sir.")["formal"] > signature("Yes.")["formal"]],
    ]
    return {
        "summary": {"passed": sum(v for _, v in rows), "total": len(rows)},
        "columns": ["Probe", "Detected expected behavior"],
        "rows": rows,
        "notes": ["Blind preferences and repair notes are recorded separately in Continuity."],
    }
