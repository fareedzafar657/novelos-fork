"""Scoped candidate selection for large PostgreSQL memory searches.

Only a short-lived connection-local shortlist. The general path remains authoritative
for protected books, story bindings, non-main perspectives and evaluation traces.
"""

import hashlib
import json
import time
from dataclasses import dataclass, replace
from itertools import chain

from sqlalchemy import text
from sqlmodel import Session

from . import index_pacing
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

# A different global snapshot can still expose exactly the same project.
# Hash fixed-width row versions in a stable order in ONE statement. Include
# file identities for table rewrites, and generation rows for index switches.
# Compare only on a primary, within the bounded lifetime of a pooled entry.
_SNAPSHOT = text(
    f"""
    SELECT count(*), bool_or({_EMBED}),
           sha256(string_agg(tidsend(m.ctid) || xidsend(m.xmin), ''::bytea ORDER BY m.ctid)),
           (SELECT sha256(string_agg(tidsend(v.ctid) || xidsend(v.xmin), ''::bytea ORDER BY v.ctid))
              FROM indexvector v WHERE v.project_id = :pid),
           (SELECT sha256(string_agg(tidsend(g.ctid) || xidsend(g.xmin), ''::bytea ORDER BY g.ctid))
              FROM indexgeneration g WHERE g.project_id = :pid),
           current_user, current_schemas(true),
           pg_relation_filenode('memory'), pg_relation_filenode('indexvector'),
           pg_relation_filenode('indexgeneration')
      FROM memory m WHERE {_SCOPE}
"""  # noqa: S608
)
# While table statistics disagree, an ordinary join can materialize a
# generation just to confirm one match. Bound the outer scan and probe the
# unique (generation_id, fingerprint) key, checking the owner on that row.
_PRESENT = text(
    f"""
    SELECT EXISTS (
        SELECT FROM (
            SELECT {_HASH} AS fingerprint FROM memory m
             WHERE {_SCOPE} AND {_EMBED} LIMIT 8
        ) eligible
        WHERE (SELECT v.project_id = :pid FROM indexvector v
                WHERE v.generation_id = :gid AND v.fingerprint = eligible.fingerprint)
    )
"""  # noqa: S608
)
_HAS_VECTORS = text("""
    SELECT EXISTS (SELECT FROM indexvector WHERE project_id = :pid AND generation_id = :gid)
""")
# The first eight may all be new or edited. Check the complete scope on
# a miss without issuing an index lookup per passage in a sparse generation.
_PRESENT_FALLBACK = text(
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


# Score each visible fingerprint once. The generation/fingerprint unique
# constraint gives at most one vector per group. Keep one missing-coverage
# sentinel outside the top 120, even if thousands of passages lack vectors.
# Ordered aggregation lets workers sort narrow rows without serializing a
# partial array per distinct fingerprint for another aggregate on the leader.
_NEAREST = text(
    f"""
    WITH grouped AS (
        SELECT {_HASH} COLLATE "C" AS fingerprint, array_agg(m.id ORDER BY m.id COLLATE "C") AS ids
          FROM memory m WHERE {_SCOPE} AND {_EMBED}
         GROUP BY 1
    ), scored AS MATERIALIZED (
        SELECT v.fingerprint, g.ids,
               1 - (v.embedding OPERATOR(public.<=>) CAST(:vector AS public.vector)) AS score
          FROM grouped g LEFT JOIN indexvector v
            ON v.project_id = :pid AND v.generation_id = :gid
           AND v.fingerprint COLLATE "C" = g.fingerprint
    )
    (SELECT * FROM scored WHERE fingerprint IS NULL LIMIT 1)
    UNION ALL
    (SELECT * FROM scored WHERE fingerprint IS NOT NULL ORDER BY score DESC, fingerprint LIMIT 120)
    ORDER BY score DESC NULLS FIRST, fingerprint
"""  # noqa: S608
)
_JSON_NEAREST = text(_NEAREST.text.replace("v.embedding", 'v."values"::text::public.vector'))

# Once coverage is proved for this revision, rank the generation before
# grouping passages. The top 120 of a superset are exact for a subset only
# when every winner belongs to that subset. Otherwise repeat the scoped scan.
_RANK_FIRST = text(
    f"""
    WITH winners AS MATERIALIZED (
        SELECT v.fingerprint,
               1 - (v.embedding OPERATOR(public.<=>) CAST(:vector AS public.vector)) AS score
          FROM indexvector v
         WHERE v.project_id = :pid AND v.generation_id = :gid
           AND public.vector_dims(v.embedding) = :width
         ORDER BY score DESC, v.fingerprint LIMIT 120
    )
    SELECT w.fingerprint, array_agg(m.id ORDER BY m.id COLLATE "C") AS ids, w.score
      FROM memory m JOIN winners w ON {_HASH} COLLATE "C" = w.fingerprint COLLATE "C"
     WHERE {_SCOPE} AND {_EMBED}
     GROUP BY w.fingerprint, w.score
     ORDER BY w.score DESC, w.fingerprint
"""  # noqa: S608
)


def _snapshot(s: Session, params: dict):
    # Sorting row versions otherwise spills to disk with the default 4 MiB
    # allowance at 100k rows. Keep the adjustment inside the read savepoint.
    with s.connection().begin_nested() as read:
        s.execute(text("SET LOCAL work_mem = '12MB'"))
        count, eligible, *versions = s.execute(_SNAPSHOT, params).one()
        read.rollback()
    # Bind the digest to the query scope even when two scopes see identical rows.
    marker = hashlib.sha256(json.dumps([params, versions], default=bytes.hex).encode()).digest()
    return count, eligible, marker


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


# Older installations can still run the sorted row-version check. Verify
# the trigger set against the actual relations resolved by this search path.
_HAS_REVISIONS = text("""
    SELECT count(*) = 9
      FROM pg_trigger t JOIN pg_class c ON c.oid = t.tgrelid
     WHERE t.tgrelid IN ('memory'::regclass, 'indexvector'::regclass, 'indexgeneration'::regclass)
       AND c.relnamespace = (SELECT relnamespace FROM pg_class
                              WHERE oid = to_regclass('retrievalrevision'))
       AND t.tgname IN ('retrieval_insert', 'retrieval_update', 'retrieval_delete')
       AND t.tgfoid = to_regprocedure('stamp_retrieval()') AND t.tgenabled IN ('O', 'A')
""")
_PROJECT_VIEW = text("""
    SELECT current_user, current_schemas(true),
           pg_relation_filenode('retrievalrevision'), pg_relation_filenode('memory'),
           pg_relation_filenode('indexvector'), pg_relation_filenode('indexgeneration'),
           (SELECT array_agg(source || ':' || stamp ORDER BY source)
              FROM retrievalrevision WHERE project_id = :pid)
     WHERE pg_current_xact_id_if_assigned() IS NULL AND NOT pg_is_in_recovery()
       AND NOT EXISTS (SELECT FROM projectaccess WHERE project_id = :pid)
       AND NOT EXISTS (SELECT FROM storyrecord WHERE project_id = :pid AND memory_id IS NOT NULL)
""")
_COUNTS = text(f"SELECT count(*), bool_or({_EMBED}) FROM memory m WHERE {_SCOPE}")  # noqa: S608


def _project_view(s: Session, params: dict) -> bytes | None:
    if (s.get_bind().dialect.server_version_info or ()) < (13,) or not s.scalar(_HAS_REVISIONS):
        return None
    row = s.execute(_PROJECT_VIEW, params).first()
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
    # Keep the last three other searches under the same snapshot and expiry.
    previous: tuple[tuple[bytes, tuple, str], ...] = ()
    candidate_ids: tuple[tuple[bytes, tuple[str, ...]], ...] = ()
    complete: tuple[str, int] | None = None


@dataclass
class Scope:
    params: dict
    count: int
    eligible: bool
    marker: bytes
    recent: _Recent | None = None
    tracked: bool = False
    quick: bool = False
    nearest_cache_hit: bool = False

    def unchanged(self, s: Session) -> bool:
        if self.tracked:
            view = _project_view(s, self.params)
            if view != self.marker:
                return False
        else:
            view = _view(s, self.params)
            if ((not self.recent or self.recent.view != view)
                    and _snapshot(s, self.params) != (self.count, self.eligible, self.marker)):
                return False
        if self.recent and view:
            s.connection().info[_SLOT] = replace(self.recent, view=view)
        return True

    def present(self, s: Session, gid: str) -> bool:
        params = {**self.params, "gid": gid}
        if s.scalar(_PRESENT, params):
            return True
        if not s.scalar(_HAS_VECTORS, params):
            return False
        # Restore planner settings before encoding or doing any other work.
        with s.connection().begin_nested() as read:
            s.execute(text("SET LOCAL enable_nestloop = off"))
            s.execute(text("SET LOCAL work_mem = '24MB'"))
            found = s.scalar(_PRESENT_FALLBACK, params)
            read.rollback()
        return found

    def nearest(self, s: Session, gid: str, vector: list) -> tuple[dict, str]:
        params = {**self.params, "gid": gid, "vector": json.dumps(vector)}
        self.nearest_cache_hit = False
        vector_key = hashlib.sha256(json.dumps([gid, vector]).encode()).digest()
        recent = self.recent
        # scope() verified this entry before encoding. Recheck all versions
        # after candidate selection in unchanged(), including on a cache hit.
        history = ()
        if recent and recent.vector_key is not None and recent.expires > time.monotonic():
            history = ((recent.vector_key, recent.matches, recent.coverage), *recent.previous)
            for key, matches, coverage in history:
                if key == vector_key and _view(s, self.params) is not None:
                    self.nearest_cache_hit = True
                    return dict(matches), coverage
        # Imports can be severely underestimated. Avoid one random index
        # probe per hash and give this sort a bounded memory allowance.
        # Roll back this read-only savepoint to restore the transaction settings.
        with s.connection().begin_nested() as read:
            s.execute(text("SET LOCAL enable_nestloop = off"))
            # Stream groups after sorting instead of keeping one live array per fingerprint.
            s.execute(text("SET LOCAL enable_hashagg = off"))
            s.execute(text("SET LOCAL work_mem = '24MB'"))
            native = has_native(s)
            if native and self.count >= 50_000:
                # Fresh statistics can underestimate the intersection of book
                # and generation, building two dense bitmaps for the same rows.
                # Favor a direct scan and allow parallel fingerprint sorting.
                s.execute(text("SET LOCAL enable_bitmapscan = off"))
                s.execute(text("SET LOCAL min_parallel_table_scan_size = '2MB'"))
            with index_pacing.scanning():
                rows = []
                deadline = time.monotonic() + 1.35 if self.quick else None

                def remaining():
                    if deadline is None:
                        return
                    millis = int((deadline - time.monotonic()) * 1000)
                    if millis < 1:
                        raise TimeoutError("Vector scan budget exhausted")
                    # Only shorten an existing server limit. The savepoint
                    # restores this setting even when PostgreSQL cancels SQL.
                    s.execute(text("""
                        SELECT set_config('statement_timeout',
                            least(nullif(setting::int, 0), :ms)::text, true)
                          FROM pg_settings WHERE name = 'statement_timeout'
                    """), {"ms": millis})

                remaining()
                if (native and self.tracked and self.count >= 50_000 and recent
                        and recent.complete == (gid, len(vector)) and recent.expires > time.monotonic()
                        and _project_view(s, self.params) == recent.view):
                    rows = s.execute(_RANK_FIRST, {**params, "width": len(vector)}).all()
                if len(rows) != 120:
                    remaining()
                    rows = s.execute(_NEAREST if native else _JSON_NEAREST, params).all()
            read.rollback()
        partial = bool(rows and rows[0].fingerprint is None)
        if partial:
            rows = rows[1:]
        if not rows:
            return {}, "awaiting refresh"
        scores = {key: float(score) for _, ids, score in rows[:120] for key in ids}
        coverage = "partial" if partial else "ready"
        if recent and len(scores) <= 256 and all(len(k) <= 128 for k in scores):
            self.recent = replace(recent, vector_key=vector_key, matches=tuple(scores.items()),
                                  coverage=coverage, previous=history[:3],
                                  complete=(gid, len(vector)) if native and not partial and len(rows) == 120 else None)
        return scores, coverage

    def candidates(self, s: Session, wanted: set[str], scored: dict):
        params = {**self.params, "ids": list(scored)}
        # Only a trigger-verified project revision can prove the absence
        # of new lexical hits. Retain IDs only, always reread visible bodies.
        cache = self.recent if self.tracked and wanted and len(scored) <= 256 else None
        key = None
        if cache and cache.expires > time.monotonic():
            key = hashlib.sha256(json.dumps([sorted(wanted), sorted(scored)]).encode()).digest()
            for digest, ids in cache.candidate_ids:
                if key == digest:
                    params["ids"] = list(ids)
                    return s.execute(text(f"""
                        SELECT m.id, m.content, m.kind, m.chapter FROM memory m
                         WHERE {_SCOPE} AND m.id = ANY(CAST(:ids AS varchar[]))
                    """), params)  # noqa: S608 - fixed scope, IDs are bound
        clauses = ["m.id = ANY(CAST(:ids AS varchar[]))", *_terms(params, wanted)]
        sql = text(
            f"""
            SELECT m.id, m.content, m.kind, m.chapter FROM memory m
             WHERE {_SCOPE} AND ({" OR ".join(clauses)})
        """  # noqa: S608
        )
        result = s.execute(sql, params)
        if cache and key:
            head = result.fetchmany(257)
            if len(head) <= 256 and all(len(row[0]) <= 128 for row in head):
                entry = (key, tuple(row[0] for row in head))
                self.recent = replace(cache, candidate_ids=(entry, *cache.candidate_ids[:3]))
            return chain(head, result)
        return result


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
    recent: _Recent | None = s.connection().info.get(_SLOT)
    revision = _project_view(s, params)
    if revision:
        # The final check brackets the count, encoding and selection. Never
        # publish a cache entry unless the same committed stamps still hold.
        if recent and recent.view == revision and recent.expires > time.monotonic():
            return Scope(params, *recent.summary, recent, tracked=True)
        count, eligible = s.execute(_COUNTS, params).one()
        if not count:
            return None
        summary = (count, eligible, revision)
        recent = _Recent(revision, time.monotonic() + 60, summary)
        return Scope(params, *summary, recent, tracked=True)
    view = _view(s, params)
    if recent and recent.view == view and recent.expires > time.monotonic():
        return Scope(params, *recent.summary, recent)
    summary = tuple(_snapshot(s, params))
    if view and recent and recent.summary == summary and recent.expires > time.monotonic():
        recent = replace(recent, view=view)
    else:
        recent = _Recent(view, time.monotonic() + 60, summary) if view else None
    snapshot = Scope(params, *summary, recent)
    return snapshot if snapshot.count else None
