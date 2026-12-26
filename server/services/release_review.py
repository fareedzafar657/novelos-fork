"""Resolve only live evidence. Release and book state store IDs, never cached answers."""

import hashlib
import json
import unicodedata
from collections import defaultdict
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlmodel import Session, col, select

from ..models import (
    BookReview,
    EvidenceClaim,
    EvidenceManifest,
    ReviewPolicy,
    SourceReceipt,
    UniverseMembership,
    UniverseRelease,
)
from ..models.base import now
from . import ocr_review

Label = Annotated[str, Field(min_length=1, max_length=160)]
Reason = Annotated[str, Field(min_length=1, max_length=600)]
OFFICIAL = {"manga", "guide", "official"}


def norm(value: str) -> str:
    return " ".join(unicodedata.normalize("NFKC", value).casefold().split())


def digest(data) -> str:
    return hashlib.sha256(json.dumps(data, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True, str_max_length=600)

    @model_validator(mode="after")
    def safe(self):
        if "\\u0000" in self.model_dump_json():
            raise ValueError("Invalid character.")
        return self


class Rule(Strict):
    domain: Label
    family: Literal["manga", "guide", "official", "wiki", "fan compilation", "original", "other"]
    rank: int = Field(ge=0, le=100)
    automatic: int | None = Field(default=None, ge=1, le=100)


class Proposal(Strict):
    receipt: Label
    unit: str = ""
    translation: str = ""
    subject: Label
    aliases: list[Label] = Field(default_factory=list, max_length=20)
    domain: Label
    attribute: Label
    value: Reason
    basis: Literal["explicit", "inferred", "estimated", "summary", "fanon", "retcon"]
    quality: int = Field(ge=0, le=100)
    copied_from: str = ""
    unseen: str = ""
    replaces: str = ""


def fact(p: dict) -> str:
    return digest([norm(p[k]) for k in ("domain", "subject", "attribute")])


def policy(s: Session, uid: str) -> dict:
    row = s.get(ReviewPolicy, uid)
    if not row:
        return {"revision": 0, "rules": [], "choices": {}, "history": []}
    return {**row.settings, "revision": row.revision}


def rule(rules: list, item: dict) -> dict:
    for r in reversed(rules):
        if norm(item["domain"]) == norm(r["domain"]) and item["family"] == r["family"]:
            return r
    return {"rank": 80 if item["family"] in OFFICIAL else 20, "automatic": None}


def originals(s: Session, uid: str) -> dict[str, EvidenceClaim]:
    return {row.id: row for row in s.exec(select(EvidenceClaim).join(
        SourceReceipt, col(SourceReceipt.id) == col(EvidenceClaim.receipt_id)
    ).where(SourceReceipt.scope == "library/" + uid).order_by(EvidenceClaim.id))}


def live(s: Session, claims: dict[str, EvidenceClaim]) -> dict[str, EvidenceClaim]:
    """Missing grants, changed visual inputs and their derivatives fail closed."""
    readings: dict[str, set[str]] = {}
    eligible = {}
    for key, row in claims.items():
        for ref in row.assertion["readings"]:
            rid = ref["receipt"]
            if rid not in readings:
                readings[rid] = {"reading-" + str(i["id"]) for i in ocr_review.annotated(ocr_review.history(s, rid))
                                 if i["current"] and not i["stale"]}
            if ref["unit"] not in readings[rid]:
                break
        else:
            eligible[key] = row
    valid = {}
    for key, row in eligible.items():
        parent = row.assertion["copied_from"]
        seen = {key}
        while parent and parent in eligible and parent not in seen:
            seen.add(parent)
            parent = eligible[parent].assertion["copied_from"]
        if not parent:
            valid[key] = row
    return valid


def decision(row: EvidenceClaim, action: str, method: str, reason: str, revision: int):
    row.decisions = [*row.decisions, {"action": action, "method": method, "reason": reason,
                                     "policy": revision, "at": now().isoformat()}]


def visible(row: EvidenceClaim, version: int | None = None) -> dict:
    return {**row.assertion, "id": row.id, "receipt": row.receipt_id, "translation": row.translation_id,
            "decisions": row.decisions[:version]}


def eligible(item: dict) -> bool:
    return bool(item["decisions"] and item["decisions"][-1]["action"] == "approve")


def manifest(s: Session, key: str) -> dict:
    row = s.get(EvidenceManifest, key)
    return row.data if row else {"members": {}, "rules": [], "choices": {}, "policy": 0}


def candidate(rows: dict[str, EvidenceClaim], settings: dict) -> dict:
    return {"members": {k: len(r.decisions) for k, r in rows.items() if eligible(visible(r))},
            "policy": settings["revision"], "rules": settings["rules"], "choices": settings["choices"]}


def projection(rows: dict[str, EvidenceClaim], data: dict, prefs: dict | None = None) -> dict:
    prefs = prefs or {}
    groups: dict[str, list] = defaultdict(list)
    rules = data["rules"] + prefs.get("rules", [])
    for key, version in sorted(data["members"].items()):
        if key in rows:
            item = visible(rows[key], version)
            item["rank"] = rule(rules, item)["rank"]
            groups[item["fact"]].append(item)
    output = {}
    for fid, accounts in groups.items():
        accounts.sort(key=lambda i: (i["origin"], i["edition"], i["id"]))
        first = accounts[0]
        replaced = {i["replaces"] for i in accounts if i["replaces"]}
        active = [i for i in accounts if i["id"] not in replaced and i["basis"] != "fanon"]
        origins = {i["origin"] for i in active if i["direct"]}
        conflict = len({norm(i["value"]) for i in active}) > 1
        choice = prefs.get("choices", {}).get(fid) or data["choices"].get(fid)
        selected = None
        reason = "No eligible account"
        state = "unknown"
        if choice:
            reason = choice["reason"]
            selected = next((i for i in accounts if i["id"] == choice["claim"]), None)
            if not selected:
                reason = "Chosen evidence unavailable. Review again."
        elif active:
            top = max(i["rank"] for i in active)
            best = [i for i in active if i["rank"] == top]
            if len({norm(i["value"]) for i in best}) == 1:
                selected = max(best, key=lambda i: (i["direct"], i["quality"], i["id"]))
                reason = f"Highest domain authority ({top}). Copies add no weight."
            else:
                state, reason = "disputed", "Conflicting accounts have equal authority."
        if selected:
            state = selected["basis"]
            if state in ("explicit", "retcon"):
                state = "verified" if selected["direct"] else "indirect"
        deviation = prefs.get("overrides", {}).get(fid)
        output[fid] = {"fact": fid, "subject": first["subject"], "domain": first["domain"],
                       "attribute": first["attribute"], "accounts": accounts, "support": len(origins),
                       "conflict": conflict, "reason": reason, "status": state, "override": deviation,
                       "selected": selected["id"] if selected else None,
                       "value": selected["value"] if selected else None}
    return output


def preferences(s: Session, pid: str, uid: str) -> dict:
    row = s.get(BookReview, pid)
    return row.preferences.get(uid, {}) if row else {}


def save_book(s: Session, pid: str, uid: str, prefs: dict, action: str, reason: str, **changes):
    row = s.get(BookReview, pid) or BookReview(project_id=pid)
    event = {"action": action, "reason": reason, "at": now().isoformat(), **changes}
    row.preferences = {**row.preferences, uid: {**prefs, "history": [*prefs.get("history", []), event]}}
    s.add(row)


def relink(s: Session, pid: str, old: UniverseRelease | None, requested: str | None):
    if old:
        prefs = preferences(s, pid, old.universe_id)
        if prefs:
            save_book(s, pid, old.universe_id, {**prefs, "mode": "pinned", "selective": {}},
                      "relink", "Confirmed release change", before=old.id, after=requested)


def attach(s: Session, old: UniverseRelease, new: UniverseRelease, rules: list, evidence: dict | None) -> list[str]:
    """Called inside the same transaction as the schema, rules and release."""
    previous = manifest(s, old.id)
    if evidence is None and "predecessor" not in previous:
        return []
    content = evidence if evidence is not None else previous
    data = {**content, "predecessor": old.id, "schema": digest(new.config.get("structure")), "rules_version": digest(rules)}
    s.add(EvidenceManifest(release_id=new.id, data=data))
    if evidence is None:
        return []
    affected = []
    links = s.exec(select(UniverseMembership).join(UniverseRelease, col(UniverseMembership.release_id) ==
                   col(UniverseRelease.id)).where(UniverseRelease.universe_id == old.universe_id)
                   .order_by(UniverseMembership.project_id).with_for_update()).all()
    for link in links:
        pid = link.project_id
        prefs = preferences(s, pid, old.universe_id)
        affected.append(pid)
        if prefs.get("mode") == "auto" and link.release_id == old.id:
            link.release_id = new.id
            save_book(s, pid, old.universe_id, prefs, "automatic", "Following approved corrections",
                      before=old.id, after=new.id)
    return affected


def book_facts(s: Session, rows: dict, key: str, prefs: dict) -> dict:
    before = projection(rows, manifest(s, key), prefs)
    versions: dict[str, dict] = {}
    for fid, version in prefs.get("selective", {}).items():
        if version not in versions:
            versions[version] = projection(rows, manifest(s, version), prefs)
        value = versions[version].get(fid)
        if value:
            before[fid] = value
        else:
            before.pop(fid, None)
    return before
