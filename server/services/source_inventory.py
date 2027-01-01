"""Registration only. No parsing, provider access, public media or remote requests."""

import hashlib
import json
import os
from pathlib import Path, PureWindowsPath
from typing import Literal
from urllib.parse import parse_qs, urlsplit

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, HttpUrl, TypeAdapter, model_validator
from sqlalchemy import delete
from sqlmodel import Session, col, select

from ..config import settings
from ..importer.parse import MAX_BYTES
from ..models import SourceAsset, SourceReceipt

Scope = Literal["book", "library"]


class Registration(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True, str_max_length=500)

    destination: Literal["candidate", "research", "reading", "voice"]
    family: Literal["manga", "guide", "wiki", "official", "fan compilation", "fanfiction", "original", "other"]
    title: str = Field(min_length=1)
    creator: str = ""
    language: str = ""
    edition: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    locator: str = Field(min_length=1)
    previous: str = ""
    storage: Literal["reference", "managed", "external", "wiki"]
    url: str = ""
    path: str = ""
    filename: str = ""
    digest: str = Field(default="", pattern="^([0-9a-f]{64})?$")
    rights: list[Literal["retain", "inspect", "extract", "quote", "embed", "style", "fetch", "vision", "translate"]] = Field(
        default_factory=list, max_length=7)

    @model_validator(mode="after")
    def permissions(self):
        if any("\x00" in x for x in self.model_dump().values() if isinstance(x, str)):
            raise ValueError("Invalid character.")
        if self.url:
            url = TypeAdapter(HttpUrl).validate_python(self.url)
            if url.username or url.password or "\\" in self.url or any(c.isspace() for c in self.url):
                raise ValueError("Enter one HTTP(S) URL without credentials.")
        if self.family == "fanfiction" and self.destination != "reading":
            raise ValueError("Fanfiction is private reading only.")
        if self.destination == "voice" and (self.family != "original" or not self.creator):
            raise ValueError("Identify the author of an original voice sample.")
        allowed = {"inspect", "retain"}
        if self.destination == "voice":
            allowed.add("style")
        elif self.destination != "reading":
            allowed.update(("quote", "embed", "extract"))
            if self.storage == "managed" and "extract" in self.rights:
                allowed.update(("vision", "translate"))
        if self.storage == "wiki":
            parsed = urlsplit(self.url)
            params = parse_qs(parsed.query, keep_blank_values=True)
            if (self.family != "wiki" or self.destination not in {"research", "candidate"}
                    or parsed.scheme != "https" or parsed.port not in (None, 443)
                    or not self.revision.isascii() or not self.revision.isdigit()
                    or params.get("oldid") != [self.revision] or set(params) - {"title", "oldid"}
                    or len(params.get("title", [])) > 1
                    or set(self.rights) - {"translate"} != {"fetch", "extract", "retain"}):
                raise ValueError("Use a permanent HTTPS wiki link with ?oldid= matching the revision and all three permissions.")
            allowed.update(("fetch", "translate"))
        elif self.storage != "managed":
            allowed.remove("retain")
        if self.storage == "reference":
            allowed.clear()
        if not set(self.rights) <= allowed or len(set(self.rights)) != len(self.rights):
            raise ValueError("Incompatible permissions.")
        if self.storage == "managed":
            if not self.digest or not self.filename or "retain" not in self.rights:
                raise ValueError("Confirm retention for the selected copy.")
        elif self.digest or self.filename:
            raise ValueError("Unexpected file.")
        if bool(self.path) != (self.storage == "external") or (self.path and "inspect" not in self.rights):
            raise ValueError("External files require a relative path and inspection permission.")
        return self


def fingerprint(data: bytes) -> str:
    if not data or len(data) > MAX_BYTES:
        raise HTTPException(413, "Select a nonempty source up to 25 MB.")
    return hashlib.sha256(data).hexdigest()


def read_external(name: str) -> bytes:
    root = os.getenv("NOVEL_OS_SOURCE_ROOT")
    parts = name.split("/")
    if not root or any(p in ("", ".", "..") or p.rstrip(" .") != p or ":" in p or "\\" in p
                       or PureWindowsPath(p).is_reserved() for p in parts):
        raise HTTPException(422, "Use a relative path inside the configured source folder.")
    try:
        base = Path(root).resolve(strict=True)
        target = base.joinpath(*parts)
        if (target.resolve(strict=True) != target or target.is_relative_to(settings().data_dir)
                or not target.is_file() or target.stat().st_nlink != 1):
            raise HTTPException(422, "Select a regular source file without links.")
        with target.open("rb") as stream:
            return stream.read(MAX_BYTES + 1)
    except (OSError, RuntimeError, ValueError) as exc:
        raise HTTPException(404, "External file is missing or inaccessible.") from exc


def external(name: str) -> str:
    return fingerprint(read_external(name))


def inventory(s: Session, scope: str) -> list[SourceReceipt]:
    return list(s.exec(select(SourceReceipt).where(SourceReceipt.scope == scope)
                       .order_by(col(SourceReceipt.created_at).desc())))


def find(s: Session, scope: str, key: str) -> SourceReceipt:
    item = s.exec(select(SourceReceipt).where(SourceReceipt.scope == scope, SourceReceipt.id == key)).first()
    if not item:
        raise HTTPException(404, "Unknown receipt.")
    return item


def review(s: Session, scope: str, data: Registration) -> tuple[str, dict]:
    if scope.startswith("library/") != (data.destination == "candidate"):
        raise HTTPException(422, "Select a library for review or a book for private use.")
    if data.previous and find(s, scope, data.previous).details["destination"] != data.destination:
        raise HTTPException(422, "A revision must keep its purpose.")
    identity = data.digest or (external(data.path) if data.path else data.url or json.dumps(
        [data.title, data.creator, data.edition, data.locator]))
    matches = sorted(r.id for r in inventory(s, scope) if r.fingerprint == identity
                     and r.details["destination"] == data.destination)
    payload = json.dumps([scope, identity, data.model_dump(), matches], sort_keys=True)
    return identity, {"duplicates": matches, "confirmation": hashlib.sha256(payload.encode()).hexdigest()}


def remove(s: Session, rows: list[SourceReceipt]) -> None:
    assets = sorted({row.asset for row in rows if row.asset})
    for digest in assets:
        s.exec(select(SourceAsset.digest).where(SourceAsset.digest == digest).with_for_update()).first()
    for row in rows:
        if row.details.get("destination") == "reading":
            from .reference_scope import forget

            forget(s, row)
        s.delete(row)
    s.flush()
    for digest in assets:
        used = select(SourceReceipt.id).where(SourceReceipt.asset == digest).exists()
        s.execute(delete(SourceAsset).where(col(SourceAsset.digest) == digest, ~used)
                  .execution_options(synchronize_session=False))
