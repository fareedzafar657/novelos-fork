"""Author review for universe evidence. Never promote book research or agent proposals."""

from copy import deepcopy
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field
from sqlalchemy import update
from sqlmodel import Session, col, select

from .. import events
from ..db import get_session
from ..models import (
    EvidenceClaim,
    Project,
    ReviewPolicy,
    SourceReceipt,
    Translation,
    Universe,
    UniverseMembership,
    UniverseRelease,
)
from ..models.base import now
from ..models.universe_schema import UniverseRuleSet
from ..services import cited_answers, evidence_context, localization, source_inventory
from ..services import release_review as rr
from . import glossary
from .universes import _commit, _membership, _release, private, publish, snapshot

router = APIRouter(tags=["evidence"], dependencies=[Depends(private)])
LIB = "/universes/{uid}/evidence"
BOOK = "/projects/{pid}/evidence"


def lock(s: Session, uid: str):
    s.execute(update(Universe).where(col(Universe.id) == uid).values(id=Universe.id))


def latest(s: Session, uid: str) -> UniverseRelease:
    base = s.exec(select(UniverseRelease).where(UniverseRelease.universe_id == uid)
                  .order_by(col(UniverseRelease.number).desc())).first()
    if not base:
        raise HTTPException(404, "Unknown universe.")
    return base


def changed(a: dict, b: dict) -> list[str]:
    return sorted(k for k in a.keys() | b.keys() if a.get(k) != b.get(k))


def checked(actual: str, expected: str):
    if actual != expected:
        raise HTTPException(409, "Review changed. Reload before confirming.")


def evidence_versions(rows: dict, members: dict) -> dict:
    return {key: {"receipt": rows[key].receipt_id, "revision": rows[key].assertion["revision"],
                  "unit": rows[key].assertion["unit"], "translation": rows[key].translation_id,
                  "decision": version} for key, version in members.items()}


@router.get(LIB)
def inbox(uid: str, s: Session = Depends(get_session)):
    base = latest(s, uid)
    current = rr.manifest(s, base.id)
    rows = rr.live(s, rr.originals(s, uid))
    settings = rr.policy(s, uid)
    draft = rr.candidate(rows, settings)
    before = rr.projection(rows, current)
    after = rr.projection(rows, draft)
    dirty = any(current[k] != draft[k] for k in draft)
    claims = [rr.visible(row) for row in rows.values()]
    token = rr.digest([base.id, draft, claims])
    return {"base": base.id, "number": base.number, "claims": claims, "policy": settings,
            "before": before, "after": after, "changes": changed(before, after),
            "dirty": dirty, "confirmation": token}


@router.post(LIB + "/claims", status_code=201)
def propose(uid: str, body: rr.Proposal, s: Session = Depends(get_session)):
    lock(s, uid)
    scope = "library/" + uid
    source = source_inventory.find(s, scope, body.receipt)
    meta = source.details
    if meta["destination"] != "candidate" or meta["family"] == "fanfiction":
        raise HTTPException(403, "Ineligible source.")
    settings = rr.policy(s, uid)
    claims = rr.live(s, rr.originals(s, uid))
    item = body.model_dump()
    fid = rr.fact(item)
    parent = claims.get(body.copied_from)
    old = claims.get(body.replaces)
    if ((body.copied_from and (not parent or parent.assertion["fact"] != fid or body.unseen))
            or (body.replaces and (not old or old.assertion["fact"] != fid or not rr.eligible(rr.visible(old))))):
        raise HTTPException(422, "Choose a live origin or approved predecessor for this same fact.")
    if body.basis == "retcon" and not old:
        raise HTTPException(422, "Identify the earlier account for a retcon.")
    direct = meta["family"] in rr.OFFICIAL and not (parent or body.unseen or body.basis in ("summary", "fanon"))
    if body.basis == "retcon" and not direct:
        raise HTTPException(422, "A retcon requires primary evidence.")
    if old and not direct:
        raise HTTPException(422, "Secondary accounts cannot replace an approved claim.")
    origin = parent.assertion["origin"] if parent else rr.digest(source.fingerprint)
    readings = []
    position = meta["locator"]
    verified_unit = False
    if body.unit:
        _, info = glossary.evidence(s, scope, glossary.Unit(receipt=body.receipt, unit=body.unit))
        position = info["position"]
        if info["review"]:
            readings.append({"receipt": body.receipt, "unit": body.unit})
        verified_unit = not info["review"]
        if info["review"] == "pending":
            raise HTTPException(409, "Review the visual reading first.")
    if body.translation:
        trans = s.get(Translation, body.translation)
        if (not trans or trans.scope != scope or trans.receipt_id != body.receipt
                or not body.unit or trans.detail["origin"].get("unit") != body.unit):
            raise HTTPException(422, "Select an aligned translation for this unit.")
        if trans.detail.get("provider"):
            raise HTTPException(409, "Check the machine draft against the original and save a manual alternative first.")
        if trans.detail["profile_revision"] != localization.profile(s, scope).revision:
            raise HTTPException(409, "Recheck this translation against current language preferences.")
        ref = trans.detail["reference"]
        if ref and ref["unit"].startswith("reading-"):
            readings.append({"receipt": ref["receipt"], "unit": ref["unit"]})
    item.update({k: meta[k] for k in ("title", "family", "edition", "revision", "language", "locator", "creator")})
    item.update(fact=fid, position=position, readings=readings, origin=origin, direct=direct,
                created=now().isoformat(), indirect=not direct)
    row = EvidenceClaim(receipt_id=body.receipt, translation_id=body.translation or None, assertion=item)
    if not rr.live(s, {**claims, row.id: row}).get(row.id):
        raise HTTPException(409, "Review the updated evidence first.")
    minimum = rr.rule(settings["rules"], item)["automatic"]
    conflict = any(r.assertion["fact"] == fid and rr.norm(r.assertion["value"]) != rr.norm(item["value"])
                   for r in claims.values())
    if (direct and verified_unit and not old and not body.translation and not conflict and body.basis == "explicit"
            and minimum is not None and body.quality >= minimum):
        rr.decision(row, "approve", "automatic", f"Direct {meta['family']} evidence met {minimum}% for {body.domain}.",
                    settings["revision"])
    s.add(row)
    result = rr.visible(row)
    _commit(s)
    return result


class Confirm(rr.Strict):
    confirmation: rr.Label
    reason: rr.Reason


class Decision(Confirm):
    ids: list[rr.Label] = Field(min_length=1, max_length=100)
    action: Literal["approve", "reject", "defer"]


def prepare(s: Session, uid: str, token: str):
    lock(s, uid)
    state = inbox(uid, s)
    checked(state["confirmation"], token)
    return state


@router.post(LIB + "/decide")
def decide(uid: str, data: Decision, s: Session = Depends(get_session)):
    state = prepare(s, uid, data.confirmation)
    rows = rr.live(s, rr.originals(s, uid))
    if len(set(data.ids)) != len(data.ids) or not set(data.ids) <= rows.keys():
        raise HTTPException(422, "Check every claim in the selection.")
    for key in data.ids:
        row = rows[key]
        if len(data.ids) > 1 and data.action == "approve" and (
            row.assertion["replaces"] or row.assertion["translation"] or row.assertion["readings"]
        ):
            raise HTTPException(422, "Review corrections and interpreted readings individually.")
        rr.decision(row, data.action, "batch" if len(data.ids) > 1 else "individual", data.reason,
                    state["policy"]["revision"])
    _commit(s)
    return {"updated": len(data.ids)}


class PolicyChange(Confirm):
    rule: rr.Rule | None = None
    fact: str = ""
    claim: str = ""


def set_rule(rules: list, rule: rr.Rule):
    return [r for r in rules if (rr.norm(r["domain"]), r["family"]) !=
            (rr.norm(rule.domain), rule.family)] + [rule.model_dump()]


@router.put(LIB + "/policy")
def policy(uid: str, data: PolicyChange, s: Session = Depends(get_session)):
    state = prepare(s, uid, data.confirmation)
    settings = deepcopy(state["policy"])
    revision = settings.pop("revision") + 1
    if data.rule:
        settings["rules"] = set_rule(settings["rules"], data.rule)
    elif data.fact:
        if data.claim:
            accounts = state["after"].get(data.fact, {}).get("accounts", [])
            if not any(i["id"] == data.claim and i["basis"] != "fanon" for i in accounts):
                raise HTTPException(422, "Choose approved evidence for this fact.")
            settings["choices"][data.fact] = {"claim": data.claim, "reason": data.reason}
        else:
            settings["choices"].pop(data.fact, None)
    else:
        raise HTTPException(422, "Choose a rule or fact.")
    settings["history"].append({**data.model_dump(exclude={"confirmation"}), "at": now().isoformat()})
    row = s.get(ReviewPolicy, uid) or ReviewPolicy(universe_id=uid)
    row.revision, row.settings = revision, settings
    s.add(row)
    _commit(s)
    return {"revision": revision}


@router.post(LIB + "/publish", status_code=201)
def release(uid: str, data: Confirm, s: Session = Depends(get_session)):
    state = prepare(s, uid, data.confirmation)
    if not state["dirty"]:
        raise HTTPException(409, "No reviewed changes to publish.")
    base = _release(s, state["base"])
    rows = rr.live(s, rr.originals(s, uid))
    draft = rr.candidate(rows, state["policy"])
    if rr.digest([base.id, draft, [rr.visible(r) for r in rows.values()]]) != data.confirmation:
        raise HTTPException(409, "Evidence changed during publication. Review again.")
    draft.update(versions=evidence_versions(rows, draft["members"]), reason=data.reason, published=now().isoformat())
    return publish(s, base, base.config, snapshot(s, base.id), evidence=draft)


@router.get("/universes/releases/{key}/evidence")
def view(key: str, s: Session = Depends(get_session)):
    release = _release(s, key)
    rows = rr.live(s, rr.originals(s, release.universe_id))
    data = rr.manifest(s, key)
    return {"manifest": data, "facts": rr.projection(rows, data),
            "unavailable": len(data["members"].keys() - rows.keys())}


def linked(s: Session, pid: str):
    link = _membership(s, pid)
    if not link:
        raise HTTPException(404, "Link a book first.")
    release = _release(s, link.release_id)
    return link, release, rr.preferences(s, pid, release.universe_id)


@router.get(BOOK)
def impact(pid: str, s: Session = Depends(get_session)):
    _, base, prefs = linked(s, pid)
    uid = base.universe_id
    head = latest(s, uid)
    rows = rr.live(s, rr.originals(s, uid))
    before = rr.book_facts(s, rows, base.id, prefs)
    after = rr.projection(rows, rr.manifest(s, head.id), prefs)
    # A template or schema change needs the existing full link preview.
    compatible = True
    if base.id != head.id:
        compatible = base.config == head.config and snapshot(s, base.id) == snapshot(s, head.id)
        old_rules, new_rules = s.get(UniverseRuleSet, base.id), s.get(UniverseRuleSet, head.id)
        compatible &= (old_rules.rules if old_rules else []) == (new_rules.rules if new_rules else [])
    mode = prefs.get("mode", "pinned")
    return {"current": base.id, "latest": head.id, "number": base.number, "target": head.number,
            "mode": mode, "compatible": compatible, "changes": changed(before, after), "facts": before, "proposed": after,
            "preferences": prefs, "confirmation": rr.digest([pid, base.id, head.id, prefs, before, after])}


class BookChange(Confirm):
    action: Literal["auto", "manual", "pinned", "adopt", "defer", "select", "undo", "reset", "prefer", "override", "rule", "inherit"]
    fact: str = ""
    claim: str = ""
    value: str = ""
    rule: rr.Rule | None = None


@router.put(BOOK)
def apply(pid: str, data: BookChange, s: Session = Depends(get_session)):
    s.execute(update(Project).where(col(Project.id) == pid).values(title=Project.title))
    link = s.exec(select(UniverseMembership).where(UniverseMembership.project_id == pid).with_for_update()).first()
    if not link:
        raise HTTPException(404, "Link a book first.")
    state = impact(pid, s)
    checked(state["confirmation"], data.confirmation)
    uid = _release(s, link.release_id).universe_id
    prefs = state["preferences"].copy()
    action, fid = data.action, data.fact
    if action in ("auto", "manual", "pinned"):
        if action == "auto" and (state["current"] != state["latest"] or prefs.get("selective")):
            raise HTTPException(409, "Adopt the latest release before enabling automatic updates.")
        prefs["mode"] = action
    elif action in ("adopt", "defer"):
        if state["mode"] == "pinned":
            raise HTTPException(409, "Change the pin mode first.")
        if action == "adopt" and not state["compatible"]:
            raise HTTPException(409, "Use the full release change preview for structural changes.")
        if action == "adopt":
            link.release_id = state["latest"]
            prefs["selective"] = {}
        else:
            prefs["deferred"] = state["latest"]
    elif action == "rule" and data.rule and data.rule.automatic is None:
        prefs["rules"] = set_rule(prefs.get("rules", []), data.rule)
    elif action == "inherit":
        prefs["rules"] = []
    elif action == "select" and fid in state["changes"] and state["mode"] == "manual" and state["compatible"]:
        prefs["selective"] = {**prefs.get("selective", {}), fid: state["latest"]}
    elif action == "undo" and fid in prefs.get("selective", {}):
        prefs["selective"] = {k: v for k, v in prefs["selective"].items() if k != fid}
    elif action == "reset" and fid:
        for section in ("choices", "overrides"):
            prefs[section] = {k: v for k, v in prefs.get(section, {}).items() if k != fid}
    elif action == "override" and data.value and fid in state["facts"]:
        prefs["overrides"] = {**prefs.get("overrides", {}), fid: {"value": data.value, "reason": data.reason}}
    elif action == "prefer" and any(i["id"] == data.claim for i in state["facts"].get(fid, {}).get("accounts", [])):
        prefs["choices"] = {**prefs.get("choices", {}), fid: {"claim": data.claim, "reason": data.reason}}
    else:
        raise HTTPException(422, "Review this choice and its scope.")
    rr.save_book(s, pid, uid, prefs, action, data.reason, before=state["current"], after=link.release_id,
                 decision=data.model_dump(exclude={"confirmation", "reason", "action"}))
    _commit(s)
    events.publish(pid, "project.updated", {"id": pid})
    return impact(pid, s)


class Lookup(rr.Strict):
    name: rr.Label


@router.post(BOOK + "/resolve")
def resolve(pid: str, data: Lookup, s: Session = Depends(get_session)):
    facts = impact(pid, s)["facts"]
    subjects = {f["subject"] for f in facts.values() if any(
        rr.norm(data.name) in {rr.norm(n) for n in [i["subject"], *i["aliases"]]} for i in f["accounts"]
    )}
    if len(subjects) != 1:
        return {"status": "ambiguous" if subjects else "unknown", "subjects": sorted(subjects), "facts": []}
    return {"status": "matched", "subjects": sorted(subjects),
            "facts": [f for f in facts.values() if f["subject"] in subjects]}


def citation(s: Session, account: dict) -> dict:
    """Use the same rights and current-unit checks as the translation workbench."""
    a = account
    result = {k: a[k] for k in ("id", "origin", "basis", "family", "rank", "quality", "value",
                                 "receipt", "unit", "direct", "copied_from", "unseen")}
    result["locator"] = f"{a['title']} · {a['edition']} r{a['revision']} · {a['language']} · {a['position']}"
    if a["unit"]:
        receipt = s.get(SourceReceipt, a["receipt"])
        if receipt:
            try:
                text, meta = glossary.evidence(s, receipt.scope, glossary.Unit(receipt=receipt.id, unit=a["unit"]))
                if meta["position"] == a["position"]:
                    result.update(preview=text[:600], box=meta["box"])
            except HTTPException as exc:
                if exc.status_code not in (403, 404, 409):
                    raise
    return result


def _snapshot(pid: str, inquiry: evidence_context.Inquiry, pack: dict) -> dict:
    # Bind the visible evidence only. A private change in a sibling book should
    # neither invalidate this answer nor become observable through the token.
    return {**pack, "snapshot": rr.digest([pid, inquiry.model_dump(mode="json"), pack])}


@router.post(BOOK + "/context")
def research_context(pid: str, data: evidence_context.Inquiry, s: Session = Depends(get_session)):
    return _snapshot(pid, data, evidence_context.assemble(s, pid, data, lambda a: citation(s, a)))


@router.post(BOOK + "/context/status")
def context_status(pid: str, data: evidence_context.Inquiry, s: Session = Depends(get_session)):
    # Never dispatch a model or return newly visible content on background checks.
    return {"snapshot": research_context(pid, data, s)["snapshot"]}


class GenerateAnswer(rr.Strict):
    inquiry: evidence_context.Inquiry
    confirmation: rr.Label


@router.post(BOOK + "/answer")
def generate_answer(pid: str, data: GenerateAnswer, s: Session = Depends(get_session)):
    def checked():
        pack = research_context(pid, data.inquiry, s)
        if (pack.get("generation") or {}).get("confirmation") != data.confirmation:
            raise HTTPException(409, "Evidence or authorization changed. Check evidence again.")
        return pack

    original = checked()
    raw = cited_answers.generate(s, pid, data.inquiry, original["cited_answer"], data.confirmation)
    # Never stream, save, or return an unchecked draft. Re-read permissions,
    # publication and source revisions after the potentially slow model call.
    s.rollback()
    current = checked()
    answer = current["cited_answer"]
    if not cited_answers.faithful(raw, answer):
        raise HTTPException(422, "Draft withheld. Its answer or citations did not match the approved evidence.")
    answer["method"] = "model"
    return current


@router.post(BOOK + "/review")
def review_selection(pid: str, data: evidence_context.Decision, s: Session = Depends(get_session)):
    pack = evidence_context.decide(s, pid, data, lambda a: citation(s, a))
    return _snapshot(pid, data.inquiry, pack)
