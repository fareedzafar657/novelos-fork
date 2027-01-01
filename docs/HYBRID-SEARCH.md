# Book search and embedding indexes

Open **Settings → Connections → Search and embedding indexes** and select a book. The first search uses keywords and requires no embedding model. Compare **Keywords**, **Vector only** and **Hybrid** with the same question. Inspect the source locator, conclusion and channel ranks. Ambiguous aliases ask for clarification.

## Scope

- Untimed author searches include eligible book memories and [published library facts](EVIDENCE.md) from the book's pinned release with its selective adoptions and local choices. Disagreements remain labelled. Private reading, unapproved claims and rejected ideas stay outside the index.
- A chapter cut limits results to memory valid then. A protected book uses its scene and audience grants for local search. It has no embedding builds or provider queries. Alternate branch and perspective searches through the API are local, isolated author reviews. Agents cannot request them.
- [Story evidence](STORY-EVIDENCE.md) and source availability are checked at read time. Restoring an old generation cannot restore a removed receipt, a withdrawn assertion or an expired permission. Refresh search after changing a book or its grants.
- Eligible material becomes searchable by keyword immediately. A library account needs source embedding rights to enter a vector build. Derived copies, aligned translations, book exceptions and indirect references without an original remain lexical. The memory encoder takes unassigned facts, preferences and decisions up to 4,000 characters. Mixed-source and dependent records stay lexical.

## Large PostgreSQL books

For main-branch narrator searches with at least 1,000 visible memories, PostgreSQL can select candidates before Python ranks them. The search still counts the full visible corpus for lexical scoring. It retains potential literal and indirect matches, including all non-ASCII passages for Unicode normalization. For indexed memories it computes exact pgvector distances against current eligible content, keeping up to 120 distinct fingerprints and the matching memory IDs.

Keyword-only searches count visible memories and collect matching IDs in one pass. They read the matching rows in the same SQL statement. If the database snapshot changes during that read or cannot be reused, the search checks the count and candidate rows again. A changed count, changed candidate version or newly restricted scope requires a retry (HTTP 409). A change to a nonmatching row that preserves the visible count and all candidate versions leaves the ranking inputs unchanged. Keyword searches keep no passage or ID cache across requests.

Protected books, books with memories linked to story records, other perspectives and branches, and detailed evaluation traces use the full visibility and ranking path. Library facts still go through release checks. Broad queries and predominantly non-ASCII books may still require scoring most passages. No migration or index rebuild is required. Sort memory settings apply only inside the search savepoints.

### Repeated searches

Before encoding a query, the large-memory search checks whether the active generation covers any eligible passage. It probes up to eight eligible fingerprints using the unique generation and fingerprint key and verifies project ownership. If all probes miss, an empty generation returns immediately. For a nonempty generation a fallback checks the full eligible scope with nested loops discouraged inside a read-only savepoint. This avoids mistaking sparse coverage for an empty index. Both passage checks enforce current visibility. The eight-passage limit applies only to this initial check. Exact ranking still considers all eligible indexed fingerprints.

For hybrid and vector queries on PostgreSQL 13+ primaries, each pooled connection may reuse one scope summary and up to four exact vector shortlists for up to 60 seconds. When project revision tracking is active, it also retains up to four sets of candidate IDs for identical lexical terms and scored IDs. Each set holds at most 256 IDs. Larger results stream normally. Cached IDs are subject to the same visibility filter and final revision check. The search groups eligible memory IDs by fingerprint before scoring, so duplicate passages share one cosine calculation. Missing vectors signal partial coverage without consuming a place in the top 120. Each request still checks eligibility, encodes the query when indexed material is available, reads current passages and ranks results.

During exact scoring, PostgreSQL orders duplicate IDs within each fingerprint group. For native vectors with at least 50,000 visible memories, the scoring statement discourages bitmap scans and sets the minimum table size for parallel scans to 2 MiB. The read savepoint restores the caller’s settings on success or error.

When a prior scan proved full coverage for this scope, generation and dimension, a changed query can score the generation first and then look up the winning passages. This requires a current project revision. The server uses the result only if all 120 winning fingerprints have visible matches. Otherwise it repeats the full scoped scan. The final revision check still applies.

### Quick hybrid

Select **Quick hybrid** under **Search and embedding indexes** to see a temporary keyword preview before the vector request. The preview carries no support verdict. Ambiguous questions stop at clarification. An error during the second request clears the preview.

For questions about memory notes, the search checks for topic overlap and
signs of the requested information before spending the response budget. For
example, a ferry timetable alone cannot answer a question about the fare.
These English and Japanese rules cover selected question types. Unusual
phrasing and translations can still hide a relevant note. Search by a
plain name or keyword to browse related notes. Memory matches remain
separate from verified canon.

Quick hybrid asks PostgreSQL to cancel large memory vector scoring after 1.35 seconds, honoring any shorter server timeout. This budget excludes encoding, library ranking, the initial keyword request and database cancellation delays. A cancelled scan shows keyword matches for memory and labels the interruption. Choose **Hybrid** to wait for regular scoring. The default API behavior is unchanged. Clients can request this limit with `mode: "hybrid"` and `quick: true`. The client handles the separate preview request.

On migrated PostgreSQL primaries, search checks transaction stamps for this project's memory, vector and generation writes before and after selection. An unrelated commit leaves the shortlist usable. The check includes the book, agent, chapter, database role, schemas and relation files. Protection and story bindings are checked directly. A new query vector or generation requires new scores. A local write disables reuse. A change during search that fails final validation requires a retry (HTTP 409).

The entry holds digests, counts, coverage and at most 256 memory IDs with scores. It contains no passage text, query text or raw vectors. Writes to unpublished generations of the same book conservatively invalidate reuse. Without the revision triggers the previous sorted row-version check remains available. Measure first searches, changed queries and repeats separately.

## Optional semantic search

For a CPU-only installation, start with one encoder loaded and one request at a time. Compare the same short passages in both languages against keyword search. Record the exact model tag, digest and returned vector length before creating the profile. Model download size alone cannot predict peak memory or response time.

NovelOS asks Ollama to reject inputs beyond its context window. A failed build leaves the active generation in place. Check the length of the passages and select a suitable model or split long entries before rebuilding. Rollback checks the saved vector count, dimensions, normalization and a similarity lookup before switching. A damaged snapshot requires a rebuild. Current source permissions still apply after a successful rollback.

1. Configure an existing loopback Ollama or OpenAI API connection. Select a multilingual embedding model available through that connection. The writing model is independent.
2. In **Permissions and spending**, choose the same book and grant the embedding operation. A background build needs manuscript permission for memory or source permission for library accounts. Interactive embedding of a question requires both content permissions because a question can contain excerpts. Agent jobs use background permissions. Use an exact model grant and a spending limit for metered calls. OpenAI uses the configured per-call ceiling. No automatic provider substitution occurs.
3. Choose the content type, provider, model, output dimension, language labels and model revision. **Build or refresh** starts a background run. Set the dimension to the actual output size. Change the revision when replacing model weights under the same name. Language labels identify a profile and do not translate queries.
4. The active profile for each content type is selected automatically. Refresh after approving new material. An identical profile reuses unchanged content fingerprints. A new profile rebuilds alongside the active one. Previously indexed book memories can contribute to agent recall. Until an index is active, legacy memory behavior remains in place.

The single indexing worker saves every newly encoded vector before requesting another. An unchanged fingerprint can be copied directly from the same book's active generation when the full profile matches. Reuse and stale staging cleanup commit up to 32 records or 32,768 vector coordinates per batch, whichever limit is reached first. During an exact PostgreSQL scan in the same server process the worker takes up to four records and yields for 100 ms instead of 25 ms after commit. It samples this signal between batches. Short scans can finish before the next sample.

Between consecutive reuse batches, the worker also waits up to 500 ms if an exact search is still running after the normal delay. The last local search to finish wakes the worker, including on failure. The worker checks the signal again to size its next batch. This wait holds no transaction or writer lock. Continuous searches can delay the next cancellation check by up to the extra wait. Encoding and cleanup use their existing delays.

A transaction-scoped PostgreSQL advisory lock serializes staging batches across workers sharing the schema. Foreground queries never request the writer lock. The copy and cleanup phase borrows one PostgreSQL connection for its duration so the worker avoids rotating the reader pool between batches. It returns that connection before any provider request. Encoding and the pause between commits happen outside the write transaction. Validation streams stored vectors in groups of 64, checks the complete fingerprint set and tests an exact match before activation. Pause and resume preserve completed work. Cancellation clears staging. Resume after cancellation starts the build again. In-flight requests can finish and incur cost. Restart recovery uses the normal job retry limit and preserves interrupted staging for manual resume. Progress and estimated remaining time appear in the panel.

Validation checks current eligibility, fingerprint coverage, dimensions, finite nonzero vectors and exact lookup. Success switches generations in one transaction and retains the previous one for rollback. A failed build leaves the active index in use. If material changes mid-build, review the changes and resume. Only authorized current fingerprints are scored.

## When a result answers a canon question

The search and evidence context responses include `sufficiency`. Read its
`decision` before presenting a canon answer. A candidate can have a verified
source and still fail to answer the question.

- `supported` identifies the final fact by `id`. For a chain, `path` lists
  every required fact ID in order and `answer` gives the requested field.
  Keep each library hit or Canon card and its selected citation together.
  A single fact retains its existing response shape.
- `clarify` asks the author to disambiguate a name or field.
- `abstain` leaves the answer unknown. Read `reason` and keep any results as
  research leads. Missing decisions also give no authority to answer.

The local check recognizes single subject and field lookups, selected aliases,
English possessive and “of” questions, and Japanese forms such as
`地名の属性は？`. It requires an eligible direct verified selection with a
locator, no unresolved conflict or book override, and a matching result in
the final pack. A matching vector, source vote, story memory or fan theory
alone cannot satisfy it. Search and the evidence drawer have different
packing limits, so each checks its own results.

### Following explicit relationships

Ask for two or three named fields in sequence. For example, with a ship's
captain recorded as Lio and Lio's home recorded as West Bay, the questions
“What is the home of the captain of the ship?” (for a subject named “the ship”)
and “the ship's captain's home” return West Bay. Japanese paths such as
`船の船長の出身は？` use the same checks. “Who studied under a student of Ash?”
follows two incoming `student_of` facts and returns the final learner's
name. It establishes no transfer of techniques.

Each forward step joins a complete recorded value to a subject or a selected
alias on the next cited fact. Reverse lookup requires exact recorded names.
Name matching uses the existing normalized text, without fuzzy matching or
guessing identities. Use unambiguous subject labels. These records have no
global entity identifiers or time intervals. Only the active author-view
library projection can support these paths. Chapter cutoffs, agent-only
searches, alternate branches and protected viewpoints cannot use them.

The traversal stops on a cycle, a missing premise, competing matches, more
than three fields or more than 50 matches at a step. It never presents a
partial chain as an answer. Lexical and hybrid ranking reserve the cited
steps ahead of distractors. Vector-only mode still requires vector hits.
All modes enforce their existing result limits and byte budgets.

Free-form paraphrases, yes/no questions, multiple claims and temporal
qualifiers can require manual review. This is a conservative field lookup,
not a general language entailment model. The Researcher prompt requests
citations and abstention from unsupported claims. Generated chat is not
automatically validated by this decision.

## Ranking and verification

Search normalizes multilingual names and glossary spellings. English word matching and Japanese character and bigram matching run over current authorized text. PostgreSQL uses exact pgvector cosine distance. SQLite computes exact cosine from the portable JSON values. No approximate index or extra database service is required.

## Native PostgreSQL storage

Migration `cb4e61a07df2` adds a stored generated `indexvector.embedding` column when pgvector is installed in `public`. PostgreSQL computes it once for existing rows and maintains it on writes, including bulk imports. The original JSON stays authoritative for portable backups and rollback. Different generations can have different widths. The search filters by book, generation and current eligibility before scoring.

The migration rewrites and locks the vector table. Allow space for the additional column, temporary copies and WAL. Rehearse on a disposable copy before starting an upgraded server against a populated database. Invalid legacy values that cannot be cast will abort the transaction. Inspect the affected generation on a copy before retrying. Downgrading to `ad607abbce30` drops the projection and preserves the original JSON. Neither direction installs or removes pgvector.

SQLite and plain PostgreSQL skip this column. If pgvector is enabled after the migration, searches can still use the previous JSON cast. To enable the projection in that case, rehearse downgrading this revision and reapplying it with pgvector available. See the [Docker width probe](DOCKER.md#synthetic-vector-width-check) for a synthetic comparison.

### PostgreSQL project revisions and vector layout

Migration `16f72ac3c891` creates the PostgreSQL-only `retrievalrevision` table and statement triggers. Each affected book gets a stamp per source table. Updates that move records invalidate both projects. Stamps roll back with the data and survive deletes to guard against ID reuse. The table retains project IDs, source names and transaction IDs. Roles that write these sources need SELECT, INSERT and UPDATE access to the stamp table. Readers need SELECT. Keep triggers enabled for imports. After maintenance that bypasses triggers, drain application connections before resuming searches. Large batches may need temporary disk for transition rows. Concurrent writes to the same book and source can wait on the same stamp.

With the generated pgvector column present, new writes prefer keeping the vector in the main table while PostgreSQL can move the JSON to TOAST. The 4,600-byte target accommodates typical 768- and 1,024-dimensional embeddings. Larger vectors can still move out of line. Expect a larger heap and potentially more total disk usage. Existing vectors stay readable with their original layout until rewritten or rebuilt. This migration takes table locks but requests no bulk rewrite. Downgrading to `cb4e61a07df2` removes the stamps and triggers and restores default TOAST targeting and external vector storage for future writes. Rehearse upgrades and downgrades on a copy first.

For short English memory questions about color, material or shape, agent recall and the keyword channel also recognize a small vocabulary of related descriptions. For example, a question about a flag's material can find a silk banner. Both a subject and a property cue must match. Indirect terms have 65% of a literal term's weight. This runs locally after eligibility checks. It adds no library aliases, changes no stored facts and needs no index rebuild. Unrecognized paraphrases still depend on literal matches or a configured encoder.

Each profile ranks its own vectors. Reciprocal rank fusion combines those ranks with lexical and structured ranks using a smoothing constant of 60. A deterministic phrase rerank considers up to 80 candidates. Hybrid ranking keeps the first result and structured matches in priority order. It moves the best lexical match and each profile's best positive vector match ahead of the other candidates, preserving their relative order. This happens before cutting the shortlist and again after reranking. Tight result and byte limits can still exclude these matches. Duplicate normalized text is returned once within the requested item and UTF-8 byte budgets. If embedding is unavailable, hybrid search uses the remaining channels. Vector-only mode never substitutes keyword results.

The retrieval evaluation suite uses fixed synthetic vectors to check ranking on the same English and Japanese questions. It measures application behavior, not the quality of a commercial or local encoder. Benchmark real models on approved material before selecting a production default. Full scans and live eligibility checks favor correctness on small collections. Large-library latency remains unqualified.

Migration 7e3b21cd4820 adds two derived tables. Portable book exports exclude them. A downgrade discards these rebuildable vectors and profile generations. It preserves the underlying books and evidence.

## Evaluating evidence retrieval

### Frozen synthetic accuracy drill

This opt-in drill needs the Docker test service on loopback port 55434 and
an already provisioned local Ollama endpoint on 127.0.0.1 port 51435. It
checks the selected model digest before embedding synthetic text. It never
downloads models. Run one encoder at a time. Ordinary tests keep embedding
disabled. The local fixture is deliberately excluded from Git. The three
UTF-8 JSON files in `.novelos-db/accuracy-v1/` must match the pinned digest in
`scripts/eval/retrieval_accuracy.py`. Keep the original private packet for
replays. Do not replace it with a manuscript.

* `corpus.json` maps opaque IDs to synthetic passages. Memory records have
  optional chapter bounds and agent restrictions. Library records have a
  subject and alias and are pinned as reference-only evidence.
* `questions.json` fixes each family's split, task, language, scope and query.
* `key.json` lists independent required IDs per family. Each receives grade 3.
  The key stays outside the project, the index and encoder requests.

Run each desired comparison and use the path it prints for the offline report.

```sh
python -m scripts.docker_db accuracy --encoder paraphrase-multilingual:278m
python -m scripts.docker_db accuracy --encoder qwen3-embedding:0.6b
python -m scripts.eval.retrieval_accuracy .novelos-db/accuracy-<run>.jsonl
```

Require a successful test exit before interpreting a report. The drill first
replays the 14 temporal regressions. Each encoder then produces 920 observations.
The 60 development and 40 held-out families run in both orders with literal,
lexical, vector and hybrid retrieval, a ten-hit limit and 420 UTF-8 bytes
including locators. Literal matching is a reference control. A further ten
development sentinels exercise each mode during a pending replacement,
revoked permission and a simulated encoder outage. These are repeated
measurements of the same families. The replacement is held at submission.

Compare forward results and inspect reverse-order differences separately.
The report resamples answerable families for the paired hybrid minus lexical
Recall@10 difference. It excludes insufficient and ambiguous cases from rank
metrics. Check empty results and clarifications separately. A returned hit
does not establish an answer. Alias queries can use keyword fallback because
the synthetic library has no embedding rights. Historical searches require the facts valid at the requested chapter.

A new memory index includes eligible shared memories with nonempty chapter
intervals, including superseded facts. Indexing still applies access and story
approval checks. Queries use the inclusive start and exclusive end chapter.
Without a chapter, only open intervals qualify. A stored vector never grants
access to the original passage.

To fill historical gaps in an existing index, rebuild the memory index with
the same profile. Unchanged fingerprints can be reused. Check the provider
and permissions first since older passages may require additional embedding
requests. Previous generations remain usable but may show partial coverage
for earlier chapters. No schema migration is needed.

Once these results inform tuning, use a new independent split to measure
generalization.

### Scoring an authorized project

Use a disposable project and a frozen list of authorized evidence IDs. Keep test questions, expected answers and traces private. For each question, compare the same chapter, agent, branch, perspective, content type, result limit and byte budget. Repeat in reverse order. Treat unavailable embeddings and keyword fallback as separate conditions.

In a test process, pass a fresh dictionary as the optional `trace` keyword to `server.services.retrieval.search`. It records eligible IDs, ranks per channel, the fused shortlist and the reranked order. Inspect the returned hits for the actual packed IDs. No trace is sent to the browser. Never include a trace in model context.

```python
from scripts.eval.retrieval_metrics import breakdown, score

groups = [{"passage-a": 3, "equivalent-a": 2}, {"independent-link": 3}]
packed = [hit["id"] for hit in result["hits"]]
metrics = score(groups, packed, trace, forbidden={"future-passage"})
rows.append(dict(metrics, phase="forward", mode=query.mode, family="chain", ms=elapsed_ms))
report = breakdown(rows)
```

Each group is one required fact. Equivalent passages can satisfy it once. Give useful context grade 1, direct support 2 and decisive evidence 3. Omit irrelevant results from the key. Empty groups at the question level (`[]`) represent no eligible answer or a clarification case. Review those results separately. A nonempty result alone does not establish support.

Reports separate conditions, modes and question families. Recall, reciprocal rank and normalized discounted gain use the first ten packed results. Precision divides distinct useful hits by the number returned up to five. Complete support checks the entire pack. Missing groups identify the first stage with no surviving alternative. For a packing miss, inspect the reranked position and byte budget to distinguish low rank from insufficient space. Always review the IDs flagged as leaks, even on questions without answers.
