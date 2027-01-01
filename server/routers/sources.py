"""Studio-only source inbox. Receipts never grant a book access to another scope."""

from fastapi import APIRouter, Depends, Form, HTTPException, UploadFile
from pydantic import BaseModel, ValidationError
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, col, select

from ..db import get_session
from ..importer.comics import Refused
from ..importer.parse import MAX_BYTES
from ..models import Project, SourceAsset, SourcePreview, SourceReceipt, Universe
from ..services import reference_scope, source_previews
from ..services import source_inventory as store
from .universes import private

router = APIRouter(prefix="/sources/{kind}/{owner}", tags=["sources"], dependencies=[Depends(private)])


def scoped(kind: store.Scope, owner: str, s: Session = Depends(get_session)) -> str:
    model = Project if kind == "book" else Universe
    if not s.exec(select(model.id).where(model.id == owner).with_for_update()).first():
        raise HTTPException(404, "Unknown source destination.")
    return kind + "/" + owner


def receipt(row: SourceReceipt) -> dict:
    return {"id": row.id, "scope": row.scope, "created_at": row.created_at, **row.details}


@router.get("")
def listing(scope: str = Depends(scoped), s: Session = Depends(get_session)):
    ready = set(s.exec(select(SourcePreview.receipt_id).join(
        SourceReceipt, col(SourceReceipt.id) == col(SourcePreview.receipt_id)).where(SourceReceipt.scope == scope)))
    return [{**receipt(r), "ready": r.id in ready} for r in store.inventory(s, scope)]


@router.get("/reading")
def reading_works(scope: str = Depends(scoped), s: Session = Depends(get_session)):
    return reference_scope.works(s, scope)


@router.post("/reading/{key}")
def reading_shelf(key: str, body: reference_scope.Request,
                  scope: str = Depends(scoped), s: Session = Depends(get_session)):
    return reference_scope.handle(s, scope, key, body)


@router.post("/preview")
def preview(data: store.Registration, scope: str = Depends(scoped), s: Session = Depends(get_session)):
    return store.review(s, scope, data)[1]


@router.post("/register", status_code=201)
def register(metadata: str = Form(), confirmation: str = Form(), file: UploadFile | None = None,
             scope: str = Depends(scoped), s: Session = Depends(get_session)):
    try:
        data = store.Registration.model_validate_json(metadata)
    except ValidationError as exc:
        raise HTTPException(422, "Check the source metadata and permissions.") from exc
    identity, review = store.review(s, scope, data)
    if confirmation != review["confirmation"]:
        raise HTTPException(409, "The source or destination changed. Preview again.")
    if (file is not None) != (data.storage == "managed"):
        raise HTTPException(422, "File does not match the approved storage method.")
    row = SourceReceipt(scope=scope, fingerprint=identity, details=data.model_dump(exclude={"digest"}))
    try:
        if file:
            content = file.file.read(MAX_BYTES + 1)
            if file.filename != data.filename or store.fingerprint(content) != identity:
                raise HTTPException(409, "File changed. Preview again.")
            if not s.exec(select(SourceAsset.digest).where(SourceAsset.digest == identity).with_for_update()).first():
                s.add(SourceAsset(digest=identity, content=content))
                s.flush()
            row.asset = identity
        # A batch can lose the response after commit. After a fresh preview,
        # reuse an identical receipt without merging editions or grants.
        if review["duplicates"]:
            for existing in store.inventory(s, scope):
                if existing.fingerprint == identity and existing.details == row.details:
                    return receipt(existing)
        s.add(row)
        s.flush()
        result = receipt(row)
        s.commit()
    except IntegrityError as exc:
        s.rollback()
        raise HTTPException(409, "Concurrent source change. Preview again.") from exc
    return result


class Check(BaseModel):
    path: str = ""


@router.post("/{key}/check")
def check(key: str, data: Check, scope: str = Depends(scoped), s: Session = Depends(get_session)):
    row = store.find(s, scope, key)
    if row.details["storage"] != "external":
        raise HTTPException(422, "Choose an external file.")
    try:
        matches = store.external(data.path or row.details["path"]) == row.fingerprint
    except HTTPException as exc:
        if exc.status_code == 404:
            return {"status": "missing"}
        raise
    if not matches:
        return {"status": "changed"}
    if data.path and data.path != row.details["path"]:
        row.details = {**row.details, "path": data.path}
        s.commit()
        return {"status": "relinked"}
    return {"status": "available"}


@router.post("/{key}/remove")
def remove(key: str, scope: str = Depends(scoped), s: Session = Depends(get_session)):
    store.remove(s, [store.find(s, scope, key)])
    s.commit()
    return {"removed": key}


class Extraction(BaseModel):
    fetch: bool = False


@router.post("/{key}/extract")
def extract(key: str, data: Extraction, kind: store.Scope, owner: str,
            scope: str = Depends(scoped), s: Session = Depends(get_session)):
    try:
        result = source_previews.process(s, scope, key, data.fetch)
    except Refused as exc:
        raise HTTPException(422, str(exc)) from exc
    scoped(kind, owner, s)
    row = store.find(s, scope, key)
    if "retain" not in row.details["rights"]:
        return result
    saved = s.get(SourcePreview, key)
    if saved:
        return saved.result
    s.add(SourcePreview(receipt_id=key, result=result))
    try:
        s.commit()
    except IntegrityError as exc:
        s.rollback()
        raise HTTPException(409, "Receipt changed during extraction. Retry this item.") from exc
    return result
