"""Request-local candidate selection for large PostgreSQL memory searches.

No persistent projection or query cache. The general path remains authoritative
for protected books, story bindings, non-main perspectives and evaluation traces.
"""

import json
from dataclasses import dataclass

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
# Group duplicate fingerprints before applying the same top-120 limit as
# exact(). A single NULL group signals missing coverage, without windowing
# all rows or transferring the IDs of unindexed passages.
_NEAREST = text(
    f"""
    WITH grouped AS (
        SELECT v.fingerprint COLLATE "C" AS fingerprint,
               array_agg(m.id) FILTER (WHERE v.fingerprint IS NOT NULL) AS ids,
               1 - (v."values"::text::public.vector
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


def _snapshot(s: Session, params: dict):
    # Sorting row versions otherwise spills to disk with the default 4 MiB
    # allowance at 100k rows. Keep the adjustment inside the read savepoint.
    with s.connection().begin_nested() as read:
        s.execute(text("SET LOCAL work_mem = '12MB'"))
        row = s.execute(_SNAPSHOT, params).one()
        read.rollback()
    return row


@dataclass
class Scope:
    params: dict
    count: int
    eligible: bool
    marker: bytes

    def unchanged(self, s: Session) -> bool:
        return _snapshot(s, self.params) == (self.count, self.eligible, self.marker)

    def present(self, s: Session, gid: str) -> bool:
        return s.scalar(_PRESENT, {**self.params, "gid": gid})

    def nearest(self, s: Session, gid: str, vector: list) -> tuple[dict, str]:
        params = {**self.params, "gid": gid, "vector": json.dumps(vector)}
        # Imports can be severely underestimated. Avoid one random index
        # probe per hash and give this sort a bounded memory allowance.
        # Roll back this read-only savepoint to restore the transaction settings.
        with s.connection().begin_nested() as read:
            s.execute(text("SET LOCAL enable_nestloop = off"))
            # Stream groups after sorting instead of keeping one live array per fingerprint.
            s.execute(text("SET LOCAL enable_hashagg = off"))
            s.execute(text("SET LOCAL work_mem = '24MB'"))
            rows = s.execute(_NEAREST, params).all()
            read.rollback()
        partial = bool(rows and rows[0].fingerprint is None)
        if partial:
            rows = rows[1:]
        if not rows:
            return {}, "awaiting refresh"
        scores = {key: float(score) for _, ids, score in rows[:120] for key in ids}
        return scores, "partial" if partial else "ready"

    def candidates(self, s: Session, wanted: set[str], scored: dict):
        # ASCII lowercasing is exact under C. Never prune Unicode text on
        # this basis: Python additionally handles NFKC, macrons and CJK.
        params = {**self.params, "ids": list(scored)}
        clauses = ["m.id = ANY(CAST(:ids AS varchar[]))"]
        if wanted:
            terms = sorted(t for t in candidate_terms(wanted) if t.isascii())
            clauses.append("octet_length(m.content) <> length(m.content)")
            if len(terms) > 16:
                clauses.append("true")
            for n, term in enumerate(terms[:16]):
                params[f"term{n}"] = term
                clauses.append(f"""strpos(lower(m.content COLLATE "C"), :term{n}) > 0""")
        sql = text(
            f"""
            SELECT m.id, m.content, m.kind, m.chapter FROM memory m
             WHERE {_SCOPE} AND ({" OR ".join(clauses)})
        """  # noqa: S608
        )
        return s.execute(sql, params)


def scope(s: Session, pid: str, agent: str, chapter: int | None) -> Scope | None:
    params = {"pid": pid, "agent": agent, "chapter": chapter}
    probe = text(f"SELECT 1 FROM memory m WHERE {_SCOPE} OFFSET 999 LIMIT 1")  # noqa: S608
    if not s.scalar(probe, params):
        return None
    snapshot = Scope(params, *_snapshot(s, params))
    return snapshot if snapshot.count else None
