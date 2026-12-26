"""In-process event bus, streamed to the browser over Server-Sent Events.

Publish from anywhere (threads included):  events.publish(project_id, "run.updated", {...})
The web app subscribes to /api/projects/{id}/events and invalidates queries.
"""

from __future__ import annotations

import asyncio
import json
import threading
from collections import defaultdict
from collections.abc import AsyncIterator
from typing import Any

_subs: dict[str, set[asyncio.Queue]] = defaultdict(set)
_lock = threading.Lock()
_loop: asyncio.AbstractEventLoop | None = None


def bind_loop(loop: asyncio.AbstractEventLoop) -> None:
    global _loop
    _loop = loop


def publish(project_id: str, type_: str, data: dict[str, Any] | None = None) -> None:
    """Thread-safe: callable from request handlers or worker threads."""
    payload = {"project_id": project_id, "type": type_, "data": data or {}}
    with _lock:
        queues = list(_subs.get(project_id, ())) + list(_subs.get("*", ()))
    for q in queues:
        if _loop and _loop.is_running():
            _loop.call_soon_threadsafe(q.put_nowait, payload)
        else:  # pragma: no cover - tests without a loop
            q.put_nowait(payload)


def for_delivery(item: dict, subscriber: str) -> dict | None:
    """Recheck queued events at delivery, including those queued before conversion."""
    from sqlmodel import Session

    from .db import engine
    from .services.access import policy

    pid = item["project_id"]
    if subscriber not in (pid, "*"):
        return None
    with Session(engine()) as s:
        p = policy(s, pid)
        if not p:
            return item
        if subscriber == "*":
            return None
        kind = item["type"]
        if kind == "run.updated":
            status = item["data"].get("status")
            if status in ("queued", "running", "cancelled", "done", "failed"):
                return {"type": kind, "data": {"status": status}}
        if kind in {"access.updated", "chapter.updated", "memory.created", "memory.updated", "agent.updated", "codex.updated"}:
            return {"type": kind, "data": {"revision": p.revision}}
        return None


async def stream(project_id: str) -> AsyncIterator[str]:
    q: asyncio.Queue = asyncio.Queue(maxsize=1000)
    with _lock:
        _subs[project_id].add(q)
    try:
        yield "event: ready\ndata: {}\n\n"
        while True:
            try:
                queued = await asyncio.wait_for(q.get(), timeout=20)
                item = await asyncio.to_thread(for_delivery, queued, project_id)
                if item is None:
                    continue
                yield f"event: {item['type']}\ndata: {json.dumps(item['data'], default=str)}\n\n"
            except asyncio.TimeoutError:
                yield ": keep-alive\n\n"
    finally:
        with _lock:
            _subs[project_id].discard(q)
