"""Scoped candidate selection for large PostgreSQL memory searches.

Only a short-lived connection-local shortlist. The general path remains authoritative
for protected books, story bindings, non-main perspectives and evaluation traces.
"""

import hashlib
import json
import time
from dataclasses import dataclass, replace

from sqlalchemy import text
from sqlmodel import Session

from .memory_terms import candidate_terms

# SQL fragments below are constants. All identifiers from the caller and all
# search terms are bound values, including the dynamically numbered terms.
# Mirrors documents() for unbound main-thread memories. Keep the predicates on
# every read, including after a potentially slow embedding provider call.
_SCOPE = """
    m.project_id = :pid
    AND (m.agent_id IS NULL OR m.agent_id = :agent)
    AND (CAST(:chapter AS integer) IS NULL OR m.valid_from_chapter <= :chapter)
    AND (m.valid_to_chapter IS NULL OR m.valid_to_chapter > :chapter)
    AND NOT EXISTS (SELECT FROM projectaccess WHERE project_id = :pid)
    AND NOT EXISTS (SELECT FROM storyrecord WHERE project_id = :pid AND memory_id IS NOT NULL)
"""
_EMBED = """(coalesce(m.agent_id, '') = '' AND m.kind IN ('decision','preference','fact')
             AND length(m.content) <= 4000)"""
# Same UTF-8 JSON bytes as release_review.digest(["memory", body]).
_HASH = """encode(sha256(convert_to('["memory", ' || to_json(m.content)::text || ']', 'UTF8')), 'hex')"""

# Within one transaction every changed row has a new tuple location or
# inserting transaction. Never retain this marker across requests.
_SNAPSHOT = text(
    f"""
    SELECT count(*), bool_or({_EMBED}),
           sha256(string_agg(tidsend(m.ctid) || xidsend(m.xmin), ''::bytea ORDER BY m.ctid))
      FROM memory m WHERE {_SCOPE}
"""  # noqa: S608
)
_PRESENT = text(
    f"""
    SELECT EXISTS (
        SELECT FROM memory m JOIN indexvector v
          ON v.project_id = m.project_id AND v.generation_id = :gid AND v.fingerprint = {_HASH}
         WHERE {_SCOPE} AND {_EMBED}
    )
"""  # noqa: S608
)
_HAS_NATIVE = text("""
    SELECT EXISTS (
        SELECT FROM pg_attribute
         WHERE attrelid = 'indexvector'::regclass AND attname = 'embedding'
           AND attgenerated = 's' AND NOT attisdropped
           AND atttypid = to_regtype('public.vector')
    )
""")


def has_native(s: Session) -> bool:
    # A plain PostgreSQL installation may enable pgvector after migrating.
    # Check the actual relation in this schema, never a process-wide flag.
    return bool(s.scalar(_HAS_NATIVE))


# Group duplicate fingerprints before applying the same top-120 limit as
# exact(). A single NULL group signals missing coverage, without windowing
# all rows or transferring the IDs of unindexed passages.
_NEAREST = text(
    f"""
    WITH grouped AS (
        SELECT v.fingerprint COLLATE "C" AS fingerprint,
               array_agg(m.id) FILTER (WHERE v.fingerprint IS NOT NULL) AS ids,
               1 - (v.embedding
                    OPERATOR(public.<=>) CAST(:vector AS public.vector)) AS score
          FROM memory m LEFT JOIN indexvector v
            ON v.project_id = m.project_id AND v.generation_id = :gid AND v.fingerprint = {_HASH}
         WHERE {_SCOPE} AND {_EMBED}
         GROUP BY 1, 3
    )
    SELECT fingerprint, ids, score FROM grouped
    ORDER BY score DESC NULLS FIRST, fingerprint COLLATE "default" LIMIT 121
"""  # noqa: S608
)
_JSON_NEAREST = text(_NEAREST.text.replace("v.embedding", 'v."values"::text::public.vector'))


def _snapshot(s: Session, params: dict):
    # Sorting row versions otherwise spills to disk with the default 4 MiB
    # allowance at 100k rows. Keep the adjustment inside the read savepoint.
    with s.connection().begin_nested() as read:
        s.execute(text("SET LOCAL work_mem = '12MB'"))
        row = s.execute(_SNAPSHOT, params).one()
        read.rollback()
    return row


# One entry per physical connection. A snapshot includes the in-progress
# transaction list as well as xmin/xmax. Never reuse across a local write:
# a transaction can see its own changes without a change to its snapshot.
_VIEW = text("""
    SELECT pg_current_snapshot()::text, current_user, current_schemas(true),
           'memory'::regclass::oid, 'indexvector'::regclass::oid
     WHERE pg_current_xact_id_if_assigned() IS NULL AND NOT pg_is_in_recovery()
""")
_SLOT = "novelos.memory_shortlist"


def _view(s: Session, params: dict) -> bytes | None:
    if (s.get_bind().dialect.server_version_info or ()) < (13,):
        return None
    row = s.execute(_VIEW).first()
    if row is None:
        return None
    return hashlib.sha256(json.dumps([params, list(row)]).encode()).digest()


@dataclass(frozen=True)
class _Recent:
    view: bytes
    expires: float
    summary: tuple[int, bool, bytes]
    vector_key: bytes | None = None
    matches: tuple = ()
    coverage: str = ""


@dataclass
class Scope:
    params: dict
    count: int
    eligible: bool
    marker: bytes
    recent: _Recent | None = None

    def unchanged(self, s: Session) -> bool:
        if self.recent and self.recent.view == _view(s, self.params):
            s.connection().info[_SLOT] = self.recent
            return True
        return _snapshot(s, self.params) == (self.count, self.eligible, self.marker)

    def present(self, s: Session, gid: str) -> bool:
        return s.scalar(_PRESENT, {**self.params, "gid": gid})

    def nearest(self, s: Session, gid: str, vector: list) -> tuple[dict, str]:
        params = {**self.params, "gid": gid, "vector": json.dumps(vector)}
        vector_key = hashlib.sha256(json.dumps([gid, vector]).encode()).digest()
        recent = self.recent
        if (recent and vector_key == recent.vector_key and recent.expires > time.monotonic()
                and recent.view == _view(s, self.params)):
            return dict(recent.matches), recent.coverage
        # Imports can be severely underestimated. Avoid one random index
        # probe per hash and give this sort a bounded memory allowance.
        # Roll back this read-only savepoint to restore the transaction settings.
        with s.connection().begin_nested() as read:
            s.execute(text("SET LOCAL enable_nestloop = off"))
            # Stream groups after sorting instead of keeping one live array per fingerprint.
            s.execute(text("SET LOCAL enable_hashagg = off"))
            s.execute(text("SET LOCAL work_mem = '24MB'"))
            rows = s.execute(_NEAREST if has_native(s) else _JSON_NEAREST, params).all()
            read.rollback()
        partial = bool(rows and rows[0].fingerprint is None)
        if partial:
            rows = rows[1:]
        if not rows:
            return {}, "awaiting refresh"
        scores = {key: float(score) for _, ids, score in rows[:120] for key in ids}
        coverage = "partial" if partial else "ready"
        if recent and len(scores) <= 256 and all(len(k) <= 128 for k in scores):
            self.recent = replace(recent, vector_key=vector_key, matches=tuple(scores.items()), coverage=coverage)
        return scores, coverage

    def candidates(self, s: Session, wanted: set[str], scored: dict):
        params = {**self.params, "ids": list(scored)}
        clauses = ["m.id = ANY(CAST(:ids AS varchar[]))", *_terms(params, wanted)]
        sql = text(
            f"""
            SELECT m.id, m.content, m.kind, m.chapter FROM memory m
             WHERE {_SCOPE} AND ({" OR ".join(clauses)})
        """  # noqa: S608
        )
        return s.execute(sql, params)


def _terms(params: dict, wanted: set[str]) -> list[str]:
    # ASCII lowercasing is exact under C. Never prune Unicode text on
    # this basis: Python additionally handles NFKC, macrons and CJK.
    if not wanted:
        return []
    terms = sorted(t for t in candidate_terms(wanted) if t.isascii())
    if len(terms) > 16:
        return ["true"]
    clauses = ["octet_length(m.content) <> length(m.content)"]
    for n, term in enumerate(terms):
        params[f"term{n}"] = term
        clauses.append(f"""strpos(lower(m.content COLLATE "C"), :term{n}) > 0""")
    return clauses


def large_scope(s: Session, pid: str, agent: str, chapter: int | None) -> dict | None:
    params = {"pid": pid, "agent": agent, "chapter": chapter}
    probe = text(f"SELECT 1 FROM memory m WHERE {_SCOPE} OFFSET 999 LIMIT 1")  # noqa: S608
    return params if s.scalar(probe, params) else None


def lexical_rows(s: Session, params: dict, wanted: set[str]) -> tuple[int, dict]:
    """Read all lexical ranking inputs in one statement, without vector state."""
    bindings = params.copy()
    predicate = " OR ".join(_terms(bindings, wanted)) or "false"
    # Count and select IDs in one pass. Fetch bodies by primary key in the
    # same MVCC snapshot. The left join preserves the count on a miss.
    sql = text(f"""
        WITH matches AS (
            SELECT count(*) AS total, array_agg(m.id) FILTER (WHERE {predicate}) AS ids
              FROM memory m WHERE {_SCOPE}
        )
        SELECT m.id, m.content, m.kind, m.chapter, m.ctid::text, m.xmin::text, matches.total
          FROM matches LEFT JOIN memory m ON m.id = ANY(matches.ids) AND {_SCOPE}
    """)  # noqa: S608
    rows = {}
    count = 0
    for key, body, kind, chapter, tid, xid, total in s.execute(sql, bindings):
        count = total
        if key is not None:
            rows[key] = (body, kind, chapter, tid, xid)
    return count, rows


def lexical_search(s: Session, params: dict, wanted: set[str]) -> tuple[int, dict]:
    before = _view(s, params)
    result = lexical_rows(s, params, wanted)
    # Avoid sorting and hashing every row on unrelated commits. Compare all
    # inputs (including candidate versions) if visibility may have changed.
    if (before is None or before != _view(s, params)) and result != lexical_rows(s, params, wanted):
        return 0, {}
    return result


def scope(s: Session, pid: str, agent: str, chapter: int | None) -> Scope | None:
    params = large_scope(s, pid, agent, chapter)
    if not params:
        return None
    view = _view(s, params)
    recent: _Recent | None = s.connection().info.get(_SLOT)
    if recent and recent.view == view and recent.expires > time.monotonic():
        return Scope(params, *recent.summary, recent)
    summary: tuple[int, bool, bytes] = tuple(_snapshot(s, params))
    recent = _Recent(view, time.monotonic() + 60, summary) if view else None
    snapshot = Scope(params, *summary, recent)
    return snapshot if snapshot.count else None
