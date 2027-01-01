"""One receipt is the retry boundary. No book writes, model calls or publication."""

import hashlib
from html.parser import HTMLParser
from urllib.parse import parse_qs, urlsplit

import httpx
from fastapi import HTTPException
from sqlmodel import Session

from ..importer import source_adapters
from ..importer.comics import Refused
from ..models import SourceAsset, SourcePreview
from ..research import browser
from . import source_inventory as store


class Permalink(HTMLParser):
    def __init__(self):
        super().__init__()
        self.revisions: set[str] = set()
        self.in_permalink = False

    def handle_starttag(self, tag, attrs):
        values = dict(attrs)
        if values.get("id") == "t-permalink":
            self.in_permalink = True
        if tag == "a" and self.in_permalink:
            self.revisions.update(parse_qs(urlsplit(values.get("href") or "").query).get("oldid", []))
            self.in_permalink = False
        if tag == "meta" and values.get("property") == "mw:Revision":
            self.revisions.add(values.get("content") or "")


def capture(details: dict) -> dict:
    try:
        body = browser.wiki_revision(details["url"])
        html = body.decode("utf-8-sig")
        marker = Permalink()
        marker.feed(html)
        if marker.revisions != {details["revision"]}:
            raise Refused("Revision not verified. Check the permanent link or register a saved copy.")
        page = browser.extract(html, details["url"], max_chars=500_001)
        if not page.text or "\x00" in page.text or "\x00" in page.title or len(page.text) > 500_000:
            raise Refused("Incomplete wiki text. Register a saved copy instead.")
        return {"format": "wiki", "sha256": hashlib.sha256(body).hexdigest(),
                "units": [{"locator": "Revision " + details["revision"], "title": page.title, "text": page.text}]}
    except Refused:
        raise
    except browser.RobotsDisallowed as exc:
        raise Refused("Site access unavailable or disallowed.") from exc
    except (browser.FetchError, httpx.HTTPError, ValueError, OSError) as exc:
        raise Refused("Could not verify this wiki page. Check the permanent link.") from exc


def process(s: Session, scope: str, key: str, fetch: bool) -> dict:
    row = store.find(s, scope, key)
    data = row.details
    storage = data["storage"]
    rights = set(data["rights"])
    if storage == "reference":
        return {"format": "citation", "units": [{"locator": data["locator"], "title": data["title"]}]}
    if data["destination"] not in {"candidate", "research"} or "extract" not in rights:
        raise HTTPException(403, "Register a separate source with extraction permission.")
    saved = s.get(SourcePreview, key)
    if saved:
        return saved.result
    if storage == "wiki" and not (fetch and {"fetch", "retain"} <= rights):
        raise HTTPException(403, "Confirm wiki access before requesting the revision.")
    identity = row.fingerprint
    content = b""
    if storage == "managed":
        asset = s.get(SourceAsset, row.asset)
        if not asset or "retain" not in rights:
            raise HTTPException(409, "Managed copy unavailable.")
        content = asset.content
    # Release the owner lock while the decoder or website is busy.
    s.commit()
    if storage == "wiki":
        result = capture(data)
    else:
        if storage == "external":
            content = store.read_external(data["path"])
        if store.fingerprint(content) != identity:
            raise HTTPException(409, "Source changed. Register a new revision.")
        result = source_adapters.preview(content, data["filename"] or data["path"])
    return result
