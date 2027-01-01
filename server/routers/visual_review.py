"""Scoped visual workspace, isolated from manuscript, canon and agent memory."""

from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import Field, ValidationError
from sqlmodel import Session, select

from .. import llm
from ..db import get_session
from ..models import Connection
from ..services import dispatch_policy as dispatch
from ..services import ocr_review as review
from .sources import scoped
from .universes import private

router = APIRouter(prefix="/sources/{kind}/{owner}/{key}/visual", tags=["sources"], dependencies=[Depends(private)])


@router.get("/{page}")
def inspect(key: str, page: int, script: Literal["eng", "jpn", "jpn_vert"] = "eng", rtl: bool = True,
            scope: str = Depends(scoped), s: Session = Depends(get_session)):
    result = review.raster(s, scope, key, page, [0, 0, 1000, 1000], "page", rtl)
    local = review.processors(script, len(result["panels"]))
    row, locator = review.source(s, scope, key, page)
    items = review.history(s, key)
    return {**result, "locator": locator, "local": local, "routes": review.routes(s, scope, row),
            "revision": len(items), "items": review.annotated(items)}


def analyze(s: Session, scope: str, key: str, data: review.Request, prior: dict | None):
    if data.reading:
        return data.reading.model_dump()
    if data.engine in ("tesseract", "rapidocr"):
        if data.engine not in review.processors(data.script, 1):
            raise HTTPException(403, "Selected OCR engine unavailable for this script or hardware.")
        return review.raster(s, scope, key, data.page, data.box, data.engine, data.rtl, data.script)
    images = []
    if prior:
        images.append(review.raster(s, scope, key, prior["page"], prior["box"], "crop")["image"])
    images.append(review.raster(s, scope, key, data.page, data.box, "crop")["image"])
    row, _ = review.source(s, scope, key, data.page)
    review.history(s, key, data.revision)
    if not any(r["engine"] == data.engine and r["model"] == data.model for r in review.routes(s, scope, row)):
        raise HTTPException(403, "Model unavailable or source processing not approved.")
    connection = s.exec(select(Connection).where(Connection.provider == data.engine)).one()
    route = llm.route_for_connection(connection, data.model)
    s.commit()
    try:
        return llm.inspect_regions(route, review.budget(scope), images, data.script)
    except dispatch.Denied as exc:
        raise HTTPException(403, str(exc)) from exc
    except Exception as exc:
        raise HTTPException(502, "Vision request failed. Check the selected model and its connection.") from exc


@router.post("")
def read(key: str, data: review.Request, scope: str = Depends(scoped), s: Session = Depends(get_session)):
    _, locator = review.source(s, scope, key, data.page)
    items = review.history(s, key, data.revision)
    prior = None
    if data.previous:
        prior = next((v for v in review.annotated(items) if v["id"] == data.previous and v["current"]
                      and not v["stale"] and (v["page"], v["order"]) < (data.page, data.order)
                      and review.region(v) != (data.page, tuple(data.box))), None)
        if not prior:
            raise HTTPException(409, "Choose a current earlier region.")
    result = analyze(s, scope, key, data, prior)
    review.source(s, scope, key, data.page)
    items = review.history(s, key, data.revision)
    try:
        item = review.entry(data, items, locator, result)
    except (ValidationError, AttributeError) as exc:
        raise HTTPException(422, "Invalid reading. Review this region manually.") from exc
    return review.append(s, key, items, [item])


class Selection(review.Strict):
    revision: int = Field(ge=1)
    ids: list[int] = Field(min_length=1, max_length=50)


@router.post("/review")
def accept(key: str, data: Selection, scope: str = Depends(scoped), s: Session = Depends(get_session)):
    review.source(s, scope, key, 1)
    items = review.history(s, key, data.revision)
    additions: list[dict] = []
    for item in review.annotated(items):
        if item["id"] not in data.ids:
            continue
        if (item["uncertain"] or item["conflict"] or not item["current"] or item["stale"]
                or item["engine"] == "manual" or item["previous"] in data.ids):
            raise HTTPException(409, "Inspect disputed or linked readings separately.")
        body = {k: v for k, v in item.items() if k in review.Request.model_fields}
        request = review.Request.model_validate({**body, "revision": data.revision, "model": "", "engine": "manual"})
        additions.append(review.entry(request, items + additions, item["locator"], item["reading"]))
    if len(additions) != len(data.ids):
        raise HTTPException(409, "Selection changed. Reopen the review.")
    return review.append(s, key, items, additions)
