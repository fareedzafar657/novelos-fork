"""Receipt-local, append-only readings. A human review is never canon approval."""

import importlib.util
import json
import shutil
import subprocess
from typing import Literal

import psutil
from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import update
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from ..importer.comics import Refused
from ..importer.source_adapters import preview
from ..models import Connection, SourceAsset, SourcePreview, SourceReceipt, VisualReview
from ..models.base import now
from . import dispatch_policy as dispatch
from .source_inventory import find


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_max_length=4000, str_strip_whitespace=True)


class Reading(Strict):
    text: str
    confidence: int = Field(ge=0, le=100)
    speakers: str = ""
    translation: str = ""
    observations: str = ""
    inference: str = ""
    continuity: str = ""

    @model_validator(mode="after")
    def valid(self):
        if not self.text and (self.speakers or self.translation):
            raise ValueError("Silent regions cannot have speakers or a translation.")
        if any("\x00" in value for value in self.model_dump().values() if isinstance(value, str)):
            raise ValueError("Invalid character.")
        return self


class Request(Strict):
    revision: int = Field(ge=0)
    page: int = Field(ge=1, le=300)
    box: list[int] = Field(min_length=4, max_length=4)
    order: int = Field(ge=1, le=999)
    previous: int = Field(default=0, ge=0)
    script: Literal["eng", "jpn", "jpn_vert"]
    rtl: bool
    threshold: int = Field(ge=1, le=100)
    engine: Literal["manual", "rapidocr", "tesseract", "ollama", "openai"]
    model: str = ""
    confirmed: bool = False
    unresolved: bool = False
    reading: Reading | None = None

    @model_validator(mode="after")
    def valid(self):
        x, y, right, bottom = self.box
        if not (0 <= x < right <= 1000 and 0 <= y < bottom <= 1000):
            raise ValueError("Invalid region.")
        if self.unresolved and self.engine != "manual":
            raise ValueError("Only a manual reading can be marked unresolved.")
        if (self.engine == "manual") != (self.reading is not None):
            raise ValueError("Provide a reading only for manual corrections.")
        if self.engine in ("ollama", "openai") and not (self.model and self.confirmed):
            raise ValueError("Confirm the selected model and region.")
        if self.engine not in ("ollama", "openai") and self.model:
            raise ValueError("Unexpected model.")
        return self


def source(s: Session, scope: str, key: str, page: int) -> tuple[SourceReceipt, str]:
    row = find(s, scope, key)
    if (not row.asset or row.details["destination"] not in ("candidate", "research")
            or not {"extract", "retain"} <= set(row.details["rights"])):
        raise HTTPException(403, "Use a managed research copy with retention and extraction rights.")
    saved = s.get(SourcePreview, key)
    units = saved.result["units"] if saved else []
    if not 1 <= page <= len(units) or not units[page - 1].get("thumbnail"):
        raise HTTPException(404, "Extract this visual page first.")
    return row, units[page - 1]["locator"]


def raster(s: Session, scope: str, key: str, page: int, box: list[int], engine: str, rtl=True, script="eng"):
    row, locator = source(s, scope, key, page)
    asset = s.get(SourceAsset, row.asset)
    if not asset:
        raise HTTPException(409, "Original unavailable.")
    data, filename = asset.content, row.details["filename"]
    s.commit()
    try:
        return preview(data, filename, {"page": page, "locator": locator, "box": box, "engine": engine,
                                            "rtl": rtl, "script": script})["units"][0]
    except Refused as exc:
        raise HTTPException(422, str(exc)) from exc


def processors(script: str, complexity: int) -> list[str]:
    options = []
    free = psutil.virtual_memory().available
    if shutil.which("tesseract"):
        try:
            packs = subprocess.run(["tesseract", "--list-langs"], capture_output=True, timeout=3,
                                   check=True).stdout.decode(errors="replace").splitlines()
            if script in packs:
                options.append("tesseract")
        except (OSError, subprocess.SubprocessError):
            pass
    if script == "eng" and free >= 768 * 1024**2 and importlib.util.find_spec("rapidocr_onnxruntime"):
        options.insert(0 if complexity > 1 and free >= 2 * 1024**3 else len(options), "rapidocr")
    return options


def budget(scope: str) -> str:
    return scope.split("/", 1)[1] if scope.startswith("book/") else dispatch.STUDIO


def routes(s: Session, scope: str, row: SourceReceipt) -> list[dict]:
    if "vision" not in row.details["rights"]:
        return []
    providers = set(s.exec(select(Connection.provider)))
    grants = dispatch.read(s, budget(scope)).grants
    # Mirror dispatch precedence so the displayed price is the applicable grant.
    selected = {}
    for grant in grants:
        if (grant.operation == "vision" and grant.source and grant.provider in providers
                and grant.task in ("", "vision") and (grant.task or grant.provider not in selected)):
            selected[grant.provider] = grant
    return sorted([{"engine": g.provider, "model": g.model, "cost": g.fixed if g.billing == "metered" else 0}
                   for g in selected.values()], key=lambda option: option["cost"])


def history(s: Session, key: str, revision: int | None = None) -> list[dict]:
    saved = s.get(VisualReview, key, populate_existing=True)
    if revision is not None and revision != (saved.revision if saved else 0):
        raise HTTPException(409, "Another review changed this source. Reopen the page.")
    return saved.history if saved else []


def region(item: dict) -> tuple:
    return item["page"], tuple(item["box"])


def annotated(items: list[dict]) -> list[dict]:
    latest = {region(item): item["id"] for item in items}
    invalid = set()
    output = []
    for item in items:
        stale = item["previous"] in invalid
        current = latest[region(item)] == item["id"]
        if stale or not current:
            invalid.add(item["id"])
        reviewed = item["engine"] == "manual" and not item["uncertain"] and not item.get("unresolved")
        output.append({**item, "current": current, "stale": stale,
                       "status": "recheck" if stale else "reviewed" if reviewed else "pending"})
    return output


def append(s: Session, key: str, items: list[dict], additions: list[dict]) -> dict:
    combined = [*items, *additions]
    if len(combined) > 2000 or len(json.dumps(combined)) > 8_000_000:
        raise HTTPException(413, "Review history limit reached. Register another revision.")
    try:
        if items:
            changed = s.connection().execute(update(VisualReview).where(
                col(VisualReview.receipt_id) == key, col(VisualReview.revision) == len(items)
            ).values(revision=len(combined), history=combined))
            if changed.rowcount != 1:
                raise HTTPException(409, "Review changed. Reload.")
        else:
            s.add(VisualReview(receipt_id=key, history=combined, revision=len(combined)))
        s.commit()
    except IntegrityError as exc:
        s.rollback()
        raise HTTPException(409, "Review changed. Reload.") from exc
    return {"revision": len(combined), "items": annotated(combined)}


def entry(data: Request, items: list[dict], locator: str, result: dict) -> dict:
    reading = Reading.model_validate({k: v for k, v in result.items() if k not in ("lines", "size")})
    item = data.model_dump(exclude={"revision", "confirmed", "reading"})
    prior = [i for i in items if region(i) == region(item)]
    conflict = any(any(i["reading"][k] != getattr(reading, k) for k in ("text", "translation", "speakers"))
                   for i in prior)
    if data.engine == "manual" and prior and reading.translation:
        last_translation = prior[-1]["reading"]["translation"]
        if last_translation and last_translation != reading.translation:
            item["unresolved"] = True
    return {**item, "id": len(items) + 1, "locator": locator, "reading": reading.model_dump(),
            "lines": result.get("lines", []), "size": result.get("size"), "conflict": conflict,
            "uncertain": reading.confidence < data.threshold, "created": now().isoformat()}
