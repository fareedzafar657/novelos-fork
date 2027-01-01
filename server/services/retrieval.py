"""Live evidence first, then multilingual lexical and exact vector ranking."""

import json
import math
import re
from collections import Counter, defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Literal

from fastapi import HTTPException
from pydantic import Field
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlmodel import Session, col, select

from .. import llm
from ..models import Connection, IndexGeneration, IndexVector, Memory, Project, SourceReceipt
from . import access, index_pacing, pg_candidates, sufficiency
from . import localization as loc
from . import release_review as rr
from . import story_evidence as story
from .memory_terms import RELATED_WEIGHT, related_terms

Kind = Literal["memory", "library"]


class Profile(rr.Strict):
    kind: Kind
    provider: Literal["ollama", "openai"]
    model: rr.Label
    dimension: int = Field(ge=1, le=8192)
    version: rr.Label = "1"
    languages: rr.Label = "en,ja"


class Query(rr.Strict):
    query: rr.Reason
    mode: Literal["lexical", "vector", "hybrid"] = "hybrid"
    quick: bool = False
    kind: Literal["all", "memory", "library"] = "all"
    chapter: int | None = Field(default=None, ge=0)
    agent: str = ""
    branch: rr.Label = "main"
    perspective: rr.Label = "narrator"
    limit: int = Field(default=8, ge=1, le=30)
    budget: int = Field(default=3600, ge=100, le=16000)


@dataclass(frozen=True)
class Document:
    key: str
    kind: str
    body: str
    status: str
    locator: str = ""
    aliases: tuple[str, ...] = ()
    subject: str = ""
    embed: bool = False
    origin: str = ""
    claim: sufficiency.Claim | None = None

    @property
    def fingerprint(self) -> str:
        return rr.digest([self.kind, self.body])


def active(s: Session, pid: str, kind: str) -> IndexGeneration | None:
    return s.exec(select(IndexGeneration).where(IndexGeneration.project_id == pid, IndexGeneration.kind == kind,
                                                IndexGeneration.status == "active")).one_or_none()


def encode(s: Session, pid: str, profile: Profile, value: str, *, background: bool) -> list[float]:
    conn = s.exec(select(Connection).where(Connection.provider == profile.provider)).first()
    if not conn:
        raise ValueError("Missing embedding connection.")
    route = llm.route_for_connection(conn, profile.model, "embedding")
    raw = llm.embed_text(route, pid, value, background=background,
                         manuscript=not background or profile.kind == "memory",
                         source=not background or profile.kind == "library")
    return normalized(raw, profile.dimension)


def normalized(raw: list, dimension: int) -> list[float]:
    if (not isinstance(raw, list) or len(raw) != dimension
            or any(type(v) not in (int, float) or not math.isfinite(v) for v in raw)):
        raise ValueError("Invalid vector.")
    length = math.hypot(*raw)
    if not math.isfinite(length) or length <= 0:
        raise ValueError("Invalid vector norm.")
    return [v / length for v in raw]


def documents(s: Session, pid: str, q: Query, *, for_index: bool = False) -> list[Document]:
    if not s.get(Project, pid):
        raise HTTPException(404, "Unknown book.")
    policy = access.policy(s, pid)
    main = q.branch == "main" and q.perspective == "narrator"
    if policy:
        access.lock(s, policy, policy.revision)
        if not main or q.kind == "library":
            return []
        scope = access.scope_for(s, policy, q.agent or None, q.chapter)
        return [Document(m.id, "memory", m.content, m.kind) for m in access.memories(s, scope)]
    output = []
    if not main and q.agent:
        return []
    if q.kind != "library":
        records = story.records(s, pid)
        states, _, _ = story.assess(s, pid, records)
        if not main:
            return [Document(r.id, "memory", d["content"], d["conclusion"]) for r in records
                    if (d := states[r.id])["branch"] == q.branch and d["perspective"] == q.perspective
                    and d["state"] in ("approved", "partial") and d["decision"] == "approved"
                    and (q.chapter is None or d["time"] <= q.chapter)]
        bound = {r.memory_id: states[r.id] for r in records if r.memory_id}
        memories = select(Memory).where(Memory.project_id == pid).execution_options(yield_per=1000)
        for m in s.exec(memories):
            if m.agent_id and (not q.agent or m.agent_id != q.agent):
                continue
            # An index spans all nonempty chapter intervals. Search always
            # selects the current or requested slice before computing scores.
            if for_index:
                if m.valid_to_chapter is not None and m.valid_to_chapter <= max(0, m.valid_from_chapter):
                    continue
            elif ((q.chapter is not None and m.valid_from_chapter > q.chapter)
                  or (m.valid_to_chapter is not None and (q.chapter is None or m.valid_to_chapter <= q.chapter))):
                continue
            item = bound.get(m.id)
            if item and (item["state"] not in ("approved", "partial") or item["decision"] != "approved"
                         or item["branch"] != "main" or item["perspective"] != "narrator"):
                continue
            # Downstream research and mixed-source summaries lack an independent embedding grant.
            allowed = not m.agent_id and m.kind in ("decision", "preference", "fact") and len(m.content) <= 4000
            if item:
                allowed &= all("chapter" in r for r in item["refs"]) and not item["depends"]
            output.append(Document(m.id, "memory", m.content, item["conclusion"] if item else m.kind,
                                   f"Chapter {m.chapter}" if m.chapter else "", embed=allowed))
    if q.kind != "memory" and main and not q.agent and q.chapter is None:
        for fid, fact in story.library(s, pid).items():
            subject = fact["subject"]
            selected = next((a for a in fact["accounts"] if a["id"] == fact["selected"]), None)
            if not selected and not fact["conflict"] and not fact["override"]:
                continue
            names = tuple(sorted({n for a in fact["accounts"] if a["basis"] != "fanon" for n in a["aliases"]}))
            label = f"{subject} · {fact['attribute']} · "
            if fact["override"]:
                output.append(Document(fid, "library", label + fact["override"]["value"], "author-defined",
                                       "Book exception", names, subject, claim=sufficiency.claim(fact, selected)))
            elif selected and selected["basis"] != "fanon":
                receipt = s.get(SourceReceipt, selected["receipt"])
                if not receipt:
                    continue
                allowed = ("embed" in receipt.details["rights"] and not selected["copied_from"]
                           and not selected["translation"] and not selected["unseen"])
                location = f"{selected['title']} / {selected['edition']} r{selected['revision']} / {selected['position']}"
                output.append(Document(fid, "library", label + selected["value"], fact["status"], location,
                                       names, subject, allowed, selected["origin"], sufficiency.claim(fact, selected)))
            elif fact["conflict"]:
                output.append(Document(fid, "library", label + "Conflicting accounts", "disputed", "", names, subject,
                                       claim=sufficiency.claim(fact, None)))
    return output


def tokens(value: str) -> set[str]:
    words = set()
    for part in re.findall(r"[\u3040-\u30ff\u3400-\u9fff]+|[^\W_]+", loc.fold(value)):
        if re.search(r"[\u3040-\u30ff\u3400-\u9fff]", part):
            words.update(part)
            words.update(part[i:i+2] for i in range(len(part) - 1))
        elif part not in {"the", "a", "is", "in", "of", "what", "where", "who", "did", "to", "was"}:
            words.add(part)
    return words


def lexical(docs: list[Document], query: str, corpus_size: int | None = None) -> dict[str, float]:
    wanted = tokens(query)
    total = len(docs) if corpus_size is None else corpus_size
    # Retain only matching terms, not a second copy of the tokenized corpus.
    matches = {}
    freq: Counter[str] = Counter()
    for doc in docs:
        bag = tokens(" ".join((doc.body, *doc.aliases)))
        related = related_terms(wanted, bag) if doc.kind == "memory" else set()
        terms = (bag & wanted) | related
        if terms:
            matches[doc.key] = (sorted(terms), related, len(bag))
            freq.update(terms)
    return {
        k: sum(math.log1p(total / freq[t]) * (RELATED_WEIGHT if t in related else 1.0)
               for t in terms) / (1 + size / 60)
        for k, (terms, related, size) in matches.items()
    }


def fingerprint_batches(s: Session, fingerprints: set[str]):
    """Bound expanded IN parameters, including during large rebuilds."""
    size = 16000 if s.get_bind().dialect.name == "postgresql" else 900
    keys = list(fingerprints)
    for start in range(0, len(keys), size):
        yield keys[start:start + size]


def exact(s: Session, generation: IndexGeneration, fingerprints: set[str], vector: list) -> dict[str, float]:
    if not fingerprints:
        return {}
    if s.get_bind().dialect.name == "postgresql":
        # Only materialize authorized fingerprints, including on older schemas.
        statement = """
            WITH eligible AS MATERIALIZED (
                SELECT fingerprint, embedding AS v FROM indexvector
                 WHERE project_id=:pid AND generation_id=:gid AND fingerprint = ANY(:allowed)
            )
            SELECT fingerprint, 1 - (v
                OPERATOR(public.<=>) CAST(:query AS public.vector)) AS similarity
              FROM eligible ORDER BY similarity DESC, fingerprint LIMIT 120
        """
        if not pg_candidates.has_native(s):
            statement = statement.replace("embedding AS v", '"values"::text::public.vector AS v')
        with index_pacing.scanning():
            result = s.execute(text(statement), {
                "pid": generation.project_id, "gid": generation.id,
                "allowed": sorted(fingerprints), "query": json.dumps(vector),
            })
            return {key: float(score) for key, score in result}
    rows = (row for batch in fingerprint_batches(s, fingerprints)
            for row in s.exec(select(IndexVector).where(IndexVector.project_id == generation.project_id,
                              IndexVector.generation_id == generation.id, col(IndexVector.fingerprint).in_(batch))))
    return {r.fingerprint: sum(x * y for x, y in zip(normalized(r.values, len(vector)), vector, strict=True))
            for r in rows}


def ordered(scores: dict[str, float]) -> list[str]:
    return sorted(scores, key=lambda k: (-scores[k], k))[:120]


# Recognize one explicitly labelled relationship per note. These edges
# affect ordering only and are never added to the canon claim projection.
_NOTE = re.compile(
    r"(?P<name>[^()\n:]{1,160}?)(?: \(also called (?P<alias>[^()\n:]{1,160})\))?"
    r"(?: [—–·-] (?P<label>[^:\n]{1,80}): |['’]s (?P<field>[^:\n]{1,80}?) is )"
    r"(?P<value>[^.!?\n]{1,200})\.?", re.IGNORECASE,
)


def memory_path(query: str, docs: list[Document]) -> tuple[str, ...]:
    """Promote only complete, unambiguous chains of eligible memory facts."""
    if not sufficiency.multi_hop(query):
        return ()
    edges = {}
    for doc in docs:
        if doc.kind != "memory" or doc.status != "fact" or len(doc.body) > 650:
            continue
        match = _NOTE.fullmatch(doc.body.strip())
        if match:
            aliases = (match["alias"],) if match["alias"] else ()
            edges[doc.key] = sufficiency.Claim(
                match["name"], match["label"] or match["field"], aliases, True, match["value"]
            )
    path = sufficiency.trace_path(query, edges)
    return path.keys if path else ()


# A similarity rank alone cannot supply a missing answer type. Apply these
# constraints only to explicit questions about notes. Plain keyword browsing,
# canon conflicts and already resolved chains retain their own selection rules.
_QUANTITY = r"\d|[〇零一二三四五六七八九十百千万億]|\b(?:zero|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|\w+teen|twenty|thirty|forty|fifty|sixty|seventy|eighty|ninety|hundred|thousand|million)\b"
_NOTE_FIELDS = (
    (r"\b(?:area|square (?:feet|metres?|meters?|miles?|kilometres?))\b|広さ|面積|平方",
     r"\b(?:square|acres?|hectares?|sq)\b|\bm2\b|平方|面積|ヘクタール"),
    (r"\b(?:price|cost|fee|fare|salary|wage|rent|toll)\b|料金|値段|価格",
     r"\b(?:costs?|price|paid|charges?|fee|fare|salary|wage|rent|toll|free|coins?)\b|[$€£¥]|料金|値段|価格|無料|円"),
    (r"\b(?:how old|age)\b|何歳", r"\b(?:aged?|years? old|turned|birthday|born)\b|歳|生まれ"),
    (r"\b(?:how deep|deepest|depth)\b|深さ", r"\b(?:deep|depth|bottom|metres?|meters?|feet|fathoms?)\b|深|底"),
    (r"\b(?:address|postcode|zip code)\b|住所", r"\b(?:address|postcode|zip|street|avenue|road|lane|lives|resides)\b|住所|丁目|番地"),
    (r"\b(?:password|passphrase|passcode)\b|合言葉|暗証番号", r"\b(?:password|passphrase|passcode|code word)\b|合言葉|暗証番号"),
    (r"\b(?:verdict|ruling|sentence)\b|判決", r"\b(?:verdict|ruled|ruling|sentenc\w*|guilty|innocent|acquitt\w*|convict\w*|dismissed)\b|判決|有罪|無罪"),
    (r"\bscore\b|得点|何点", r"\b(?:scor\w*|points?|draw|tie|goals?)\b|\d+[-:–]\d+|得点|[一二三四五六七八九十\d]点|引き分け"),
    (r"\bhow many\b|何人", _QUANTITY + r"|\b(?:draw|tie|none|scoreless)\b|引き分け"),
    (r"\bwho (?:built|designed|invented|created)\b|設計者は", r"\b(?:built|made|created|invented|designed|designer|architect|builder|engineer)\b|設計|建て|作った"),
)


def note_filter(question: str) -> Callable[[str], bool] | None:
    text = loc.fold(question)
    if not (question.rstrip().endswith(("?", "？")) or re.match(
            r"^(?:who|what|when|where|why|how|which)\b", text)):
        return None
    # Asking why a price changed does not require a price quote.
    if re.match(r"^(?:why|when|where)\b", text):
        return None
    fields = _NOTE_FIELDS
    future = re.match(r"^who will (\w{3,})\b", text)
    if future and future[1] not in {"have", "become", "take", "get"}:
        fields = ((future[0], r"\b" + re.escape(future[1]) + r"\w*\b"),)
    for field, evidence in fields:
        if re.search(field, text):
            anchors = tokens(re.sub(field, " ", text)) - {
                "how", "many", "much", "does", "for", "which", "when", "have", "are", "from",
                "and", "will", "their", "its", "with", "that", "this", "his", "her", "she", "they",
            }
            anchors = {t for t in anchors if len(t) > 1 and t not in {"は何", "のは", "です", "すか"}}

            def matches(body: str, evidence=evidence, anchors=anchors) -> bool:
                folded = loc.fold(body)
                if re.search(r"\b(?:unknown|unspecified|undisclosed|not recorded)\b|不明|未定", folded):
                    return False
                return bool(re.search(evidence, folded) and (not anchors or anchors & tokens(body)))

            return matches
    return None


def rank(docs: list[Document], q: Query, semantic: dict[str, float], *, expanded: str = "",
         trace: dict | None = None, corpus_size: int | None = None, path: tuple[str, ...] = ()) -> list[dict]:
    query = expanded or q.query
    terms = loc.fold(query)
    by_id = {d.key: d for d in docs}
    structured = {d.key for d in docs if d.subject and any(
        loc.contains(terms, loc.fold(name)) for name in (d.subject, *d.aliases))}
    channels = {}
    if q.mode != "vector":
        words = lexical(docs, query, corpus_size)
        ordered_matches = sorted(structured, key=lambda k: (-words.get(k, 0), k))
        channels["structured"] = list(dict.fromkeys((*path, *ordered_matches)))[:80]
        channels["lexical"] = ordered(words)
    ranks: dict[str, dict] = defaultdict(dict)
    if q.mode != "lexical":
        # Separate profiles need independent ranks. Cosines are not comparable across models.
        for kind in ("memory", "library"):
            scores = {k: v for k, v in semantic.items() if k in by_id and by_id[k].kind == kind and v > 0}
            for n, key in enumerate(ordered(scores), 1):
                ranks[key]["vector"] = n
    for name, keys in channels.items():
        for n, key in enumerate(keys, 1):
            ranks[key][name] = n
    fused = {k: sum(1 / (60 + pos) for pos in positions.values()) for k, positions in ranks.items()}
    # With RRF(60), even two weak matches can outrank a channel's best
    # single-language or cross-language hit. Keep the existing winner and
    # structured priority, then reserve the channel leaders before both cuts.
    leaders = {k for k, positions in ranks.items()
               if q.mode == "hybrid" and (positions.get("lexical") == 1 or positions.get("vector") == 1)}

    def promote(order: list[str]) -> list[str]:
        if path and q.mode != "vector":
            return list(path) + [k for k in order if k not in path]
        if not leaders:
            return order
        first = order[0]
        return sorted(order, key=lambda k: k != first and "structured" not in ranks[k] and k not in leaders)

    shortlist = promote(sorted(ranks, key=lambda k: ("structured" not in ranks[k], -fused[k], k)))[:80]
    # Deterministic rerank on a bounded pool, without sending evidence to a second model.
    def priority(k: str):
        phrase = loc.fold(q.query) in loc.fold(by_id[k].body)
        bonus = 0.004 if phrase and q.mode == "hybrid" else 0
        return "structured" not in ranks[k], -fused[k] - bonus, k

    result = []
    seen = set()
    remaining = q.budget
    reranked = promote(sorted(shortlist, key=priority))
    if trace is not None:
        # In-process evaluation only. Never include candidate lists in API responses.
        trace.clear()
        trace.update(eligible=[d.key for d in docs], channels=dict(ranks), fused=shortlist,
                     reranked=reranked)
    accepts_note = note_filter(q.query) if not path and q.kind != "library" else None
    for key in reranked:
        d = by_id[key]
        if accepts_note and d.kind == "memory" and not accepts_note(d.body):
            continue
        identity = rr.norm(d.body)
        cost = len((d.body + d.locator).encode())
        if identity in seen or cost > remaining:
            continue
        seen.add(identity)
        remaining -= cost
        result.append({"id": d.key, "kind": d.kind, "text": d.body, "status": d.status,
                       "locator": d.locator, "ranks": ranks[key], "rrf": round(fused[key], 7)})
        if len(result) == q.limit:
            break
    return result


def resolve(s: Session, pid: str, q: Query, docs: list[Document]) -> tuple[str, list]:
    query = loc.fold(q.query)
    expanded = [q.query]
    ambiguous: list[str] = []
    if q.branch == "main" and q.perspective == "narrator" and not q.agent and q.chapter is None and not access.policy(s, pid):
        scope = "book/" + pid
        release, aliases = loc.pinned(s, scope)
        profiles = [loc.profile(s, scope)]
        if release:
            from ..models import UniverseRelease

            row = s.get(UniverseRelease, release)
            if row:
                profiles.append(loc.profile(s, "library/" + row.universe_id))
        matched = set()
        for profile in profiles:
            for hit in loc.matches(profile, aliases, q.query, "", ""):
                if hit["match"] in matched:
                    continue
                matched.add(hit["match"])
                if hit["ambiguous"]:
                    ambiguous.extend(t["preferred"] for t in hit["choices"])
                else:
                    term = hit["choices"][0]
                    expanded.extend([term["preferred"], term["original"]])
    names: dict[str, set] = defaultdict(set)
    for d in docs:
        for name in d.aliases:
            if loc.contains(query, loc.fold(name)):
                names[loc.fold(name)].add(d.subject)
    for subjects in names.values():
        if len(subjects) > 1 and not any(loc.contains(query, loc.fold(n)) for n in subjects):
            ambiguous.extend(subjects)
    return " ".join(expanded), sorted(set(ambiguous))


def semantic_scores(s: Session, pid: str, docs: list[Document], query: str,
                    scope: pg_candidates.Scope | None = None) -> tuple[dict, dict]:
    scores = {}
    coverage = {}
    queries: dict[tuple, list] = {}
    for kind in ("memory", "library"):
        eligible = [d for d in docs if d.kind == kind and d.embed]
        database = scope if kind == "memory" else None
        if not eligible and not (database and database.eligible):
            continue
        generation = active(s, pid, kind)
        if not generation:
            coverage[kind] = "no active index"
            continue
        try:
            profile = Profile(**generation.profile)
            route = (profile.provider, profile.model, profile.version, profile.dimension, profile.languages)
            if database:
                with s.begin_nested():
                    present = database.present(s, generation.id)
                if not present:
                    coverage[kind] = "awaiting refresh"
                    continue
                queries[route] = encode(s, pid, profile, query, background=False)
                try:
                    with s.begin_nested():
                        matches, coverage[kind] = database.nearest(s, generation.id, queries[route])
                except (DBAPIError, TimeoutError) as exc:
                    if not database.quick or (isinstance(exc, DBAPIError)
                                              and getattr(exc.orig, "sqlstate", "") != "57014"):
                        raise
                    coverage[kind] = "scan interrupted"
                    continue
                scores.update(matches)
                continue
            allowed = {d.fingerprint for d in eligible}
            indexed: set[str] = set()
            for batch in fingerprint_batches(s, allowed):
                indexed.update(s.exec(select(IndexVector.fingerprint).where(
                    IndexVector.project_id == pid, IndexVector.generation_id == generation.id,
                    col(IndexVector.fingerprint).in_(batch))))
            if not indexed:
                coverage[kind] = "awaiting refresh"
                continue
            if route not in queries:
                queries[route] = encode(s, pid, profile, query, background=False)
            query_vector = queries[route]
            with s.begin_nested():
                distances = exact(s, generation, indexed, query_vector)
            scores.update({d.key: distances[d.fingerprint] for d in eligible if d.fingerprint in distances})
            coverage[kind] = "ready" if indexed == allowed else "partial"
        except Exception:
            coverage[kind] = "unavailable"
    return scores, coverage


def search(s: Session, pid: str, q: Query, *, trace: dict | None = None) -> dict:
    if trace is not None:
        trace.clear()
    scope = None
    lexical_params = None
    if (trace is None and q.kind != "library" and q.branch == "main" and q.perspective == "narrator"
            and s.get_bind().dialect.name == "postgresql"):
        s.flush()
        if q.mode == "lexical":
            lexical_params = pg_candidates.large_scope(s, pid, q.agent, q.chapter)
        else:
            scope = pg_candidates.scope(s, pid, q.agent, q.chapter)
            if scope:
                scope.quick = q.quick and q.mode == "hybrid"
    # Library aliases still participate in expansion, ambiguity and fusion.
    scoped = scope is not None or lexical_params is not None
    selection = q.model_copy(update={"kind": "library"}) if scoped else q
    docs = [] if scoped and q.kind == "memory" else documents(s, pid, selection)
    expanded, ambiguous = resolve(s, pid, q, docs)
    if ambiguous:
        if trace is not None:
            trace.update(eligible=[d.key for d in docs], ambiguity=ambiguous)
        return {"sufficiency": sufficiency.clarify(), "hits": [], "ambiguity": ambiguous, "coverage": {}, "fallback": False}
    scores, coverage = ({}, {}) if q.mode == "lexical" else semantic_scores(s, pid, docs, q.query, scope)
    fallback = q.mode != "lexical" and not scores
    if scoped or any(v != "no active index" for v in coverage.values()):
        # A grant, release or manuscript may change during a slow provider request.
        s.expire_all()
        current = [] if scoped and q.kind == "memory" else documents(s, pid, selection)
        if set(docs) != set(current) or resolve(s, pid, q, current) != (expanded, ambiguous):
            raise HTTPException(409, "Search scope changed. Run the search again.")
    effective = q.model_copy(update={"mode": "lexical"}) if fallback and q.mode == "hybrid" else q
    total = None
    # A paraphrase can omit an entire field ("born" -> "birthplace").
    # Keep its downstream rows in the scoped PostgreSQL candidate set.
    wanted: set[str] = set()
    if (lexical_params or scope) and effective.mode != "vector":
        wanted = tokens(expanded)
        if sufficiency.multi_hop(q.query):
            wanted.update(tokens(sufficiency.search_terms(q.query)))
    if lexical_params:
        count, rows = pg_candidates.lexical_search(s, lexical_params, wanted)
        if not count:
            raise HTTPException(409, "Search scope changed. Run the search again.")
        total = len(docs) + count
        for key, (body, kind, chapter, _, _) in rows.items():
            docs.append(Document(key, "memory", body, kind, f"Chapter {chapter}" if chapter else ""))
    elif scope:
        total = len(docs) + scope.count
        for key, body, kind, chapter in scope.candidates(s, wanted, scores):
            docs.append(Document(key, "memory", body, kind, f"Chapter {chapter}" if chapter else ""))
        if not scope.unchanged(s):
            raise HTTPException(409, "Search scope changed. Run the search again.")
    claims = {d.key: d.claim for d in docs if d.claim}
    selection = sufficiency.select_evidence(q.query, claims)
    priority = selection.priority(claims)
    if not priority and effective.mode != "vector" and q.kind != "library":
        priority = memory_path(q.query, docs)
    hits = rank(docs, effective, scores, expanded=expanded, trace=trace, corpus_size=total, path=priority)
    cited = {h["id"] for h in hits if h["kind"] == "library" and h["locator"]}
    decision = sufficiency.assess(q.query, claims, cited, selection=selection)
    return {"sufficiency": decision, "hits": hits, "ambiguity": [],
            "coverage": coverage, "fallback": fallback and q.mode == "hybrid"}
