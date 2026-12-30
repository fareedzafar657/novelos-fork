"""Local author review. Never dispatch a manuscript selection or promote a search hit."""

import json
import re
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field
from sqlmodel import Session, select

from ..models import Chapter, FindingReview, Memory, Project
from ..models.base import now
from . import access, cited_answers, retrieval, sufficiency
from . import release_review as rr
from . import story_evidence as story
from .continuity import continuity_findings


class Anchor(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    number: int = Field(ge=1)
    revision: int = Field(ge=0)
    start: int = Field(ge=0)
    quote: str = Field(min_length=1, max_length=2000)


class Inquiry(rr.Strict):
    query: rr.Reason
    anchor: Anchor | None = None
    candidate: rr.Reason | None = None
    chapter: int | None = Field(default=None, ge=0)
    branch: rr.Label = "main"
    perspective: rr.Label = "narrator"


class Decision(rr.Strict):
    inquiry: Inquiry
    finding: rr.Label
    confirmation: rr.Label
    action: Literal["dismiss", "exception", "appeal", "revoke"]
    scope: Literal["passage", "scene", "chapter", "book"]
    reason: rr.Reason


def passage(s: Session, pid: str, a: Anchor) -> dict:
    ch = s.exec(select(Chapter).where(Chapter.project_id == pid, Chapter.number == a.number)
                .with_for_update().execution_options(populate_existing=True)).first()
    if not ch or ch.revision != a.revision:
        raise HTTPException(409, "Chapter changed. Select the passage again.")
    return story.passage(ch, a.quote, start=a.start)


def contradiction(text: str, subject: str, rule: str) -> bool:
    """Conservative English condition check. Do not treat missing detail as a violation."""
    for sentence in re.split(r"[.!?\n]", text.casefold()):
        if rr.norm(subject) not in rr.norm(sentence):
            continue
        for verb, obj in re.findall(r"\bmust ([a-z]+) (?:the |that |a |an )?([a-z]+)\b", rule.casefold()):
            if verb == "not":
                continue
            stem = verb.removesuffix("e")
            if re.search(rf"\bwithout {stem}(?:e)?ing (?:the |that |a |an )?{obj}\b", sentence):
                return True
    return False


def review_keys(pid, q, ref, finding):
    base = [pid, q.branch, q.perspective, q.chapter, finding["id"]]
    chapter = [ref["chapter"], ref["revision"]]
    return {scope: rr.digest([base, scope, *parts]) for scope, parts in {
        "passage": [*chapter, ref["start"], ref["hash"]],
        "scene": [*chapter, ref["scene"]],
        "chapter": chapter,
        "book": [],
    }.items()}


def attach_review(s, pid, q, ref, finding):
    keys = review_keys(pid, q, ref, finding)
    history = []
    current = None
    for key in keys.values():
        row = s.get(FindingReview, key)
        if row:
            history.extend(row.history)
            if not current and row.history[-1]["action"] != "revoke":
                current = row.history[-1]
    finding.update(decision=current, history=sorted(history, key=lambda h: h["at"])[-8:],
                   confirmation=rr.digest([keys, history, finding]))


def assemble(s: Session, pid: str, q: Inquiry, preview) -> dict:
    if q.candidate and q.anchor:
        raise HTTPException(422, "Choose either a saved selection or a candidate.")
    if not s.get(Project, pid):
        raise HTTPException(404, "Unknown book.")
    ref = passage(s, pid, q.anchor) if q.anchor else None
    policy = access.policy(s, pid)
    author = not policy and q.chapter is None and q.branch == "main" and q.perspective == "narrator"
    cut = q.chapter if q.chapter is not None else ref["number"] if ref else None
    if policy and ref and cut != ref["number"]:
        raise HTTPException(409, "Use the saved scene's disclosure settings.")
    req = retrieval.Query(query=q.query, chapter=cut, mode="lexical", kind="memory",
                          branch=q.branch, perspective=q.perspective, limit=12)
    docs = retrieval.documents(s, pid, req)
    # Only the already authorized set may contribute binding rules.
    permitted = {d.key for d in docs}
    memories = {m.id: m for m in s.exec(select(Memory).where(Memory.project_id == pid)) if m.id in permitted}
    if cut is not None and not policy:
        docs = [d for d in docs if not (m := memories.get(d.key)) or (m.chapter or 0) <= cut]
    rules = [d for d in docs if (m := memories.get(d.key)) and access.mandatory(m)]
    result: dict = {"sufficiency": sufficiency.abstain(), "rules": [], "cards": [], "findings": [], "gaps": [], "ambiguity": [],
              "scope": "Author comparison" if author else "Restricted story view", "anchor": ref}
    gaps = result["gaps"]
    if not author:
        gaps.append("Only eligible story records are shown. Library and unrestricted citations are withheld.")
    remaining = 16000

    def include(section, item):
        nonlocal remaining
        cost = len(json.dumps(item, ensure_ascii=False).encode())
        if cost > remaining:
            notice = "Context limit reached. Narrow the question to inspect omitted material."
            if notice not in gaps:
                gaps.append(notice)
            return False
        remaining -= cost
        result[section].append(item)
        return True

    for rule in sorted(rules, key=lambda d: d.key):
        if not include("rules", rule.body):
            result["rules"] = []
            gaps.append("Mandatory rules exceed the limit. Review book memory before answering.")
            return result

    facts = story.library(s, pid) if author else {}
    by_id: dict[str, retrieval.Document] = {}
    claims = {}
    for fid, f in facts.items():
        accounts = f["accounts"]
        claims[fid] = sufficiency.claim(f, next((a for a in accounts if a["id"] == f["selected"]), None))
        names = tuple(sorted({n for a in accounts if a["basis"] != "fanon" for n in a["aliases"]}))
        body = " · ".join([f["subject"], f["attribute"], *(a["value"] for a in accounts)])
        by_id[fid] = retrieval.Document(fid, "library", body, f["status"], aliases=names, subject=f["subject"])
    pool = [*by_id.values(), *docs]
    lookup = req.model_copy(update={"chapter": q.chapter})
    expanded, ambiguous = retrieval.resolve(s, pid, lookup, pool)
    if ambiguous:
        result["sufficiency"] = sufficiency.clarify()
        result["ambiguity"] = ambiguous[:12]
        gaps.append("Clarify the name before choosing evidence.")
        return result
    # Rank fact groups together so a low-ranked disagreement cannot disappear behind copies.
    scores = retrieval.lexical(pool, expanded)
    if len(scores) > 12:
        gaps.append("Showing the twelve highest ranked matches. Narrow the question for more detail.")
    findings: list[dict] = []
    records = story.records(s, pid) if author else []
    states = story.assess(s, pid, records)[0] if records else {}
    bound = {r.memory_id: states[r.id] for r in records if r.memory_id}
    memory = {d.key: d for d in docs}
    selection = sufficiency.select_evidence(q.query, claims)
    required = selection.path.keys if selection.path else ()
    priority = selection.priority(claims) or retrieval.memory_path(q.query, docs)
    ordered = dict.fromkeys((*priority, *retrieval.ordered(scores)))
    for key in list(ordered)[:12]:
        if key in memory:
            d = memory[key]
            citations: list[dict] = []
            item = bound.get(key)
            if item:
                for r, valid in zip(item["refs"], item["checks"], strict=True):
                    if not valid or r.get("context"):
                        continue
                    if "chapter" in r and (cut is None or r["number"] <= cut):
                        ch = s.get(Chapter, r["chapter"])
                        if ch and r["revision"] == ch.revision:
                            citations.append({"locator": f"Chapter {ch.number} · scene {r['scene']} · {r['start']}–{r['end']}",
                                              "preview": ch.text[r["start"]:r["end"]][:600]})
                        else:
                            gaps.append("A passage moved. Recheck its offsets before citing it.")
                    elif "research" in r and cut is None:
                        source = story.sources(s, pid)[r["research"]]
                        citations.append({"locator": source.title + " · " + source.url, "preview": source.excerpt[:600]})
                    elif "fact" in r and r["fact"] in facts:
                        citations.extend(preview(a) for a in facts[r["fact"]]["accounts"] if a["id"] == r["claim"])
            include("cards", {"id": key, "view": "Story", "title": d.locator or "Book memory",
                              "value": d.body, "status": d.status, "citations": citations,
                              "reason": item["explanation"] if item else "Story context only. No independent verification."})
            continue
        f = facts[key]
        title = f"{f['subject']} · {f['attribute']}"
        for fan in (False, True):
            accounts = [a for a in f["accounts"] if (a["basis"] == "fanon") == fan]
            if not accounts:
                continue
            accounts.sort(key=lambda a: (a["id"] != f["selected"], not a["direct"], a["origin"]))
            selected = next((a for a in accounts if a["id"] == f["selected"]), None)
            replaced = {a["replaces"] for a in accounts if a["replaces"]}
            reason = "Excluded from canon." if fan else f"{f['reason']} Independent primary origins: {f['support']}."
            status = "fanon" if fan else f["status"]
            if selected and status == "verified":
                # Ranking also searches old editions and alternatives. Even a full
                # lexical match is not proof that a proposed answer follows.
                terms = retrieval.tokens(q.query) - {"do", "does"}
                claim = " ".join([title, selected["value"], *selected["aliases"]])
                if key in required:
                    reason = f"Evidence for step {required.index(key) + 1}. " + reason
                elif key not in selection.matches and (not terms or not terms <= retrieval.tokens(claim)):
                    status = "related evidence"
                    reason = "Partial match only. Leave unsupported details unknown. " + reason
                    gaps.append(f"{title} does not cover all terms in the question.")
                else:
                    reason = "Verification applies only to this recorded fact. " + reason
            if len(accounts) > 8:
                gaps.append("More accounts exist. Open library review to inspect all editions.")
            card = {"id": key, "title": title, "view": "Fanon" if fan else "Canon",
                    "value": "Reference only" if fan else selected["value"] if selected else "Unresolved",
                    "status": status, "reason": reason,
                    "citations": [dict(preview(a), selected=a["id"] == f["selected"],
                                       superseded=a["id"] in replaced) for a in accounts[:8]]}
            if not include("cards", card) or fan:
                continue
            if not selected or not selected["direct"]:
                gaps.append(f"{title} needs direct, unambiguous support.")
            if f["override"]:
                include("cards", {"id": key, "title": title, "view": "Story", "status": "author-defined",
                                  **f["override"], "citations": []})
            selected_text = q.candidate or (ref["quote"] if ref else "")
            if not selected_text:
                continue
            if f["conflict"]:
                findings.append({"id": rr.digest([key, card]), "kind": "Source disagreement", "severity": "warning",
                                 "confidence": "Disputed", "reason": title + " · " + f["reason"],
                                 "suggestion": "Compare the editions or record a book preference.", "source": key})
            elif (selected and selected["direct"] and f["status"] == "verified" and not f["override"]
                  and contradiction(selected_text, f["subject"], selected["value"])):
                findings.append({"id": rr.digest([key, selected["id"]]), "kind": "Condition conflict",
                                 "severity": "critical", "confidence": "Explicit rule, possible wording conflict",
                                 "reason": title + " · " + selected["value"],
                                 "suggestion": "Show the required action, revise the negation or mark an exception.",
                                 "source": key})

    if ref and author:
        for f in continuity_findings(s, pid, ref["number"], persist=False):
            spans = f.get("spans") or []
            if not any(r["chapter"] == ref["number"] and r["quote"] and r["quote"] in ref["quote"] for r in spans):
                continue
            findings.append({"id": rr.digest([f["key"], spans]), "kind": f["kind"], "severity": f["severity"],
                             "confidence": "Review quoted passages", "reason": f["message"],
                             "suggestion": f.get("suggestion") or "Compare the passages.", "spans": spans})
    for finding in findings[:8]:
        if ref:
            attach_review(s, pid, q, ref, finding)
        else:
            finding.update(confirmation="", history=[], decision=None)
        include("findings", finding)
    cited = {c["id"] for c in result["cards"] if c["view"] == "Canon" and c["status"] == "verified"
             and any(a["selected"] and a["locator"] and not a["superseded"] for a in c["citations"])}
    result["sufficiency"] = sufficiency.assess(q.query, claims, cited, selection=selection)
    if result["sufficiency"]["decision"] == "supported":
        answer = cited_answers.compose(result, facts)
        if answer:
            result["cited_answer"] = answer
            result["generation"] = cited_answers.offer(s, pid, q, answer)
        else:
            result["sufficiency"] = sufficiency.abstain("A citation could not be verified. Review the source.")
    if result["sufficiency"]["decision"] != "supported":
        gaps.append("No verified canon answer. Add or review an eligible primary source.")
    if (q.candidate or ref) and not result["findings"]:
        gaps.append("No explicit conflict detected in the checked rules. Unstated conditions remain unassessed.")
    if not result["cards"]:
        gaps.append("No matching support. Leave the answer unknown.")
    result["gaps"] = list(dict.fromkeys(gaps))[:16]
    return result


def decide(s: Session, pid: str, data: Decision, preview):
    s.exec(select(Project).where(Project.id == pid).with_for_update()).first()
    result = assemble(s, pid, data.inquiry, preview)
    finding = next((f for f in result["findings"] if f["id"] == data.finding), None)
    if not result["anchor"] or not finding:
        raise HTTPException(409, "Finding changed. Check the passage again.")
    key = review_keys(pid, data.inquiry, result["anchor"], finding)[data.scope]
    row = s.get(FindingReview, key) or FindingReview(id=key, project_id=pid)
    if row.history and row.history[-1]["request"] == rr.digest(data.model_dump()):
        return result
    if finding["confirmation"] != data.confirmation:
        raise HTTPException(409, "Decision changed. Review the current evidence.")
    if data.action == "revoke" and (not row.history or row.history[-1]["action"] == "revoke"):
        raise HTTPException(409, "No active decision at this scope.")
    row.history = [*row.history, {"scope": data.scope, "action": data.action, "reason": data.reason,
                                 "at": now().isoformat(), "request": rr.digest(data.model_dump())}]
    s.add(row)
    s.commit()
    return assemble(s, pid, data.inquiry, preview)
