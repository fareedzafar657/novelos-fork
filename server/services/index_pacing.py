"""Yield staging writes to exact searches without blocking readers."""

import threading
from contextlib import contextmanager

from sqlalchemy import text
from sqlmodel import Session

_readers = 0
_guard = threading.Condition()


@contextmanager
def scanning():
    """Local pressure signal only. No mutex is held during database work."""
    global _readers
    with _guard:
        _readers += 1
    try:
        yield
    finally:
        with _guard:
            _readers -= 1
            if not _readers:
                _guard.notify_all()


def pause_for_search() -> bool | None:
    """Wait between reuse or cleanup batches. Return None if idle, False on timeout."""
    with _guard:
        if not _readers:
            return None
        # Release the mutex while waiting. Continuous scans still permit a
        # small batch and another cancellation check after half a second.
        return _guard.wait_for(lambda: _readers == 0, timeout=0.5)


def limits(dimension: int) -> tuple[int, float]:
    """Bound both rows and coordinates per commit, then yield outside the transaction."""
    with _guard:
        busy = _readers > 0
    rows = min(32, max(1, 32768 // dimension))
    return (min(rows, 4), 0.100) if busy else (rows, 0.025)


def writer(s: Session):
    # The job pool already serializes a single server. Serialize just the
    # staging transaction across servers sharing a PostgreSQL schema too.
    if s.get_bind().dialect.name == "postgresql":
        s.execute(text("""
            SELECT pg_advisory_xact_lock(hashtext(current_schema()), hashtext('novelos.index.stage'))
        """))
