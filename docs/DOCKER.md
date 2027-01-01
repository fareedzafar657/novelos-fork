# Running Novel OS in Docker

## Local PostgreSQL and pgvector for native development

Use Docker Desktop in Linux container mode or Docker Engine with Compose v2 or newer.
Run from the repository root with a local Docker context. The database stack leaves the
studio, API, CLI providers and Ollama on the host. It never starts the app, edits `.env`,
mounts the workspace data directory or imports any SQLite data.

| Service | Local endpoint | Database | Login | Persistent volume |
| --- | --- | --- | --- | --- |
| dev | 127.0.0.1:55433 | novel_os_dev | novel_dev | novelos-database_development |
| test | 127.0.0.1:55434 | novel_os_test | novel_test | novelos-database_testing |

```bash
python -m scripts.docker_db up
python -m scripts.docker_db status
# In your project virtual environment, install the client and test dependencies once
python -m pip install -r requirements-dev.txt "psycopg[binary]>=3.1"
python -m scripts.docker_db migrate
python -m scripts.docker_db test
python -m scripts.docker_db backup
# Optional, keeps both volumes
python -m scripts.docker_db stop
```

- `up` creates four independent passwords in the ignored `.novelos-db/` directory on
  first use. Restrict access to your OS account and keep a protected copy. Recover missing
  files from that copy. Changing a file does not rotate credentials inside an existing volume.
- The pinned PostgreSQL 16 image initializes the vector extension and non-superuser
  logins on empty volumes. Health checks authenticate and query the vector type. Each
  service has its own network and restarts with Docker unless explicitly stopped.
  Run `up` again to resume. Avoid `down -v` because it destroys persistent data.
- `migrate` applies Alembic head to development only. `test` runs manuscript review, scoped Voice DNA, selective merges, branch impact, character perspectives, timeline, authorship, Director, writing mode, private reference, evidence review, hybrid search,
  migration, rollback and recovery suites with a dedicated test URL and disposable schemas.
  Both commands pass settings only to child processes. For a local database client, use
  the login above and the matching `dev_app` or `test_app` password file. A live workspace
  cutover is a separate operation.
- Pause development writes for `backup`. It streams a custom-format dump, restores it into
  a newly created scratch database in the development container, compares the migration
  revision, vector version and distance, table count and project/chapter counts, then drops
  the scratch database. Successful dumps appear under `.novelos-db/backups/`. A
  `.partial` file has not passed verification. These are unencrypted database-only
  backups. Save roles, credentials and media separately and keep an encrypted off-machine copy.
  For recovery, use `pg_restore --exit-on-error` with a fresh empty database on a compatible
  cluster with the same roles and pgvector available. Inspect the result before any switch.

The temporary migration rehearsal in `compose.pgvector.yaml` remains independent on port
55432. The full app stack below uses a separate Compose file and configuration.

### Synthetic recovery and search drill

With the local **test** service running, run `python -m scripts.docker_db drill`.
It requires the test client dependencies, including Pillow, and Docker Compose access.
It checks the test endpoint on port 55434, uses disposable schemas, and writes the
latest JUnit results to `.novelos-db/drill.xml`. The drill does not run the development
backup command. Allow time and free storage for 100,000 short synthetic passages.

The recovery exercise dumps one synthetic schema, copies its media, removes the
original synthetic history and image, and creates a fresh database in the test
container. A truncated restore must roll back. The intact archive must restore
all table contents and the matching media before the app reopens. It then checks
versions, a private review, pinned memory, evidence lookup, provider denial and
source withdrawal. The temporary database is dropped on exit. This tests logical
recovery within one cluster. It cannot establish survival of host or volume loss.
Keep restored systems offline until grants, later withdrawals, credentials and
queued work have been reconciled against current policy.

Search probes use a deterministic three-dimensional query vector and prebuilt
fixture rows at 32, 1,000, 10,000 and 100,000 passages. They require the expected
hit and full hybrid coverage. The first and repeat timings include TestClient
and database work. One warm sample is a smoke check only. Provider latency,
index construction, competing work and browser interaction require separate
measurements before making performance claims.

### Retrieval latency matrix

Run these commands from the repository root with the test service running.
Use the path printed by the first command for the second.

```sh
python -m scripts.docker_db latency
python -m scripts.retrieval_latency .novelos-db/latency-YYYYMMDD-HHMMSS.jsonl
```

Allow several minutes. Avoid running another test suite during the drill.
The runner verifies the loopback test port and uses a disposable schema per
size. It records one JSON line per request in the ignored database directory.
Check the pytest exit status first. An interrupted, duplicated or failed sample
set cannot produce a complete summary.

Each size (32, 1k, 10k and 100k short memories) exercises lexical and hybrid
API searches under three conditions. Idle has no drill writer. Ingestion
upserts 64 synthetic memories per batch in another book. Index maintenance
upserts 256 vectors into that book's unpublished generation. Both simulations
use one synchronous writer with a 250 ms pause after each commit. They isolate
the cost of concurrent commits without running an encoder or a full rebuild.
The writer has no work queue. The overlap count measures requests during
which at least one of these commits completed.

For each condition and mode three fresh connection pools give three first
requests and 102 warm requests. The application, operating system and database
page caches stay warm. Each session alternates changes between two selective
queries with immediate repeats. The deterministic three-dimensional vectors
exercise shortlist invalidation without measuring real embedding cost.
The runner checks the top hit and fallback status on every request and
requires ready hybrid coverage. SQL phase times cover cursor execution only.
Nearest scan counts apply to the optimized PostgreSQL path at 1,000 or more
eligible memories. Smaller books use the general retrieval path.

The offline summary separates first, changed and repeated queries, reports
nearest-rank p95 and flags results against the proposed warm budgets of
300 ms for lexical lookup and 2 seconds for hybrid. Treat these as local
diagnostics for selective synthetic searches. Capture host and container
resource use separately. Record any competing workload and retain raw
observations locally with the tested revision.

For a focused keyword run, use `python -m scripts.docker_db lexical` and then
`python -m scripts.retrieval_latency --lexical-only .novelos-db/lexical-YYYYMMDD-HHMMSS.jsonl`
with the printed filename. This runs the same four sizes and three writer
conditions with 102 warm searches each. The default report still requires
both modes and rejects keyword-only results as incomplete.

### Synthetic vector width check

To run the **full native matrix**, use one command at a time. Each run
writes a separate ignored JSONL file and requires the stored pgvector
projection. Substitute each printed filename in the last command.

```sh
python -m scripts.docker_db latency --dimension 768
python -m scripts.docker_db latency --dimension 1024
python -m scripts.retrieval_latency .novelos-db/latency-768-YYYYMMDD-HHMMSS.jsonl
```

Each width produces 2,520 searches, including 102 warm observations and
three first requests in each of 24 conditions. Allow tens of minutes and
several GiB of Docker disk space for generated data, WAL and index updates.
The runner builds distinct dense distractors from deterministic pairs of
half-vectors. Each half has norm approximately 1/√2. Identical passages share
a fingerprint. Queries alternate between a target and a perturbed version,
with an immediate repeat of each. The index writer rotates 256 dense samples
of the same width in a second project. All vectors are synthetic. No model
is contacted or loaded.

The drill checks the stored width and native column before searching.
At 1,000 or more visible passages each session must scan each distinct
hybrid query before reporting a cache hit for it. The report counts
`nearest_scans` and `nearest_cache_hits` separately. A query change can
return to a previously scored vector, so changed-query p95 includes reuse.
Old reports without cache instrumentation still require a scan at each
query change. Smaller books use the general pgvector path.
The report rejects mixed widths, missing native verification and loaded
conditions with no observed warm write overlap. The relation size is
measured after seeding, before the background writer starts. Compare
widths separately and keep first requests out of the warm p95.

### Search during an index refresh

Run `python -m scripts.docker_db indexing` separately. The drill uses the
test service and synthetic 1,024-dimensional vectors. It searches 100,000
passages while the application worker copies matching fingerprints into
an unpublished generation in another book. Each of three sessions starts a
fresh worker, measures 35 searches and cancels the staging work afterward.
The ignored `.novelos-db/indexing-*.jsonl` report records search timings,
observed batch sizes and rows per second during each search window, plus
p95 across the 102 warm requests. A batch counts after its post-commit delay.
Require a successful exit and the final summary before using these results.

#### Optional larger test cache

To investigate repeated stalls on large vector scans, compare the standard
configuration with the override below. It reserves 1 GiB for PostgreSQL
shared buffers and allows 256 MiB of dynamic shared memory. Check available
Docker and host memory first. Use an initialized test service with no active
tests. Switching profiles recreates only the test container and retains its
volume. The development service stays untouched.

```sh
docker compose -p novelos-database -f compose.database.yaml -f compose.database.large-test.yaml up -d --no-deps --wait test
python -m scripts.docker_db indexing
docker compose -p novelos-database -f compose.database.yaml up -d --no-deps --wait test
```

Run the last command even if the drill fails. Compare the same workload
across profiles. Report initial requests separately, then split warm
requests into changed vectors (odd steps) and repeats (even steps).
A larger cache can increase cold-start time and host memory pressure.

This measures reuse during foreground activity. It excludes provider calls,
initial queue time and final validation. The fixed 256-vector upsert stress
test in the latency matrix remains separate. The two workloads have different
write rates and cannot substitute for each other.

### Initial search diagnostics

Run these commands separately on an otherwise idle test service.

```sh
python -m scripts.docker_db diagnose
python -m scripts.docker_db diagnose --analyze
```

Each command creates its own randomly named database on the test service.
The setup account enables pgvector, I/O timing and auto_explain there.
The application still connects as novel_test. The runner drops the temporary
database on exit, including after a test failure. Both runs use the indexing
drill above. The second explicitly analyzes memory, indexvector and
indexgeneration after loading the synthetic rows. Automatic maintenance
stays enabled in both runs. Allow extra disk space for temporary files and WAL.

To investigate contention, run `python -m scripts.docker_db diagnose --analyze --contention`
on an otherwise idle Docker test service with Linux cgroup v2 I/O, CPU and pressure
counters. Omit `--analyze` to observe automatic statistics collection after loading.
This variant runs three sessions of four paired blocks. Each half of a block issues
nine distinct exact hybrid searches. Both halves use identical synthetic vectors,
alternating which condition runs first. The second project's staging worker either
commits batches normally or waits between transactions. Automatic maintenance and
writeback can still run while staging is paused.

Match requests by `session` and `pair`, comparing `active` true with false.
The drill checks equal ranked hits, ready coverage, a fresh exact plan per request,
and staging progress only in active windows. Each nine-request window ends with a
summary of staged rows and test-container counter differences. The counters cover
the sampling boundaries as well as the searches. They include other test-service
activity. `rbytes` and `wbytes` sum Linux device accounting, `cpu_us` measures CPU
time and `io_stall_us` measures time with at least one task stalled on I/O.
PostgreSQL shared reads can hit the OS cache. Neither those reads nor the
container counters give a direct measurement of physical host disk latency.

To isolate the extra wait between reuse batches, run
`python -m scripts.docker_db diagnose --adaptive` on the same test service.
Add `--analyze` for an explicit statistics refresh. The worker stays active
in both halves. Match by `session` and `pair` and compare `policy` values
`baseline` (ordinary batch limits and delays) and `adaptive` (also wait up to
500 ms for exact searches). Both require identical ranked results and a fresh
exact plan per request. Use a successful exit to confirm all sessions completed.

For each policy, divide total window `rows` by the sum of `end - start` to
compare committed rows per second. This comparison counts progress at commit
before the worker's normal delay. Window summaries also include `pauses`,
`timeouts` (waits that reached the cap) and `pause_seconds`. Both paired drills
record `cpu_stall_us`, the Linux CPU pressure counter for time with at least one
runnable container task waiting for CPU. It includes all test service processes
and cannot attribute a stall to a specific search or measure host saturation.

The printed JSONL report contains timings for each request, including the
eligible-vector existence check (`present`), exact scoring (`nearest`) and
candidate fetch. Plans for these statements taking at least 5 ms include
estimated and actual rows per loop, scan types, buffer counters and I/O
times. SQL, expressions and parameter values are excluded from the report.
Plan counters include descendants. Use the root for statement totals.

The adjacent `.stats.jsonl` contains settings and samples roughly every
100 ms. Match each request's `started` Unix time to nearby sample `ts`
values. Each relations entry contains the table name, live and dead row
estimates, modifications since analysis, last automatic analysis, last
automatic vacuum and last manual analysis. The ordinary role may see null
phase names in a nonempty maintenance array. Use timestamps to confirm
completed maintenance. Counters can lag and short events can be missed.

After a successful diagnostic, run `python -m scripts.retrieval_wal <report.jsonl>`
with the printed report path. This offline command reads the matching stats file.
It estimates each exact scan's interval from plan duration and notice arrival,
then matches sampled PostgreSQL process IDs against the plan backend and its
parallel workers. Each activity tuple contains PID, parallel leader PID, wait
type and wait event. Counts are observations per process, not elapsed time.
An empty sample set cannot rule out brief waits.

For example, `search/LWLock/WALWrite` means the search waited for the WAL
write lock. `other/IO/WALSync` records a different backend waiting for a sync.
Overlap cannot identify the lock holder. Compare the plan's WAL bytes with
these samples. A scan can generate zero WAL and still wait for a flush.
Use the plan's read and write milliseconds and the leader's sampled
`search_data_io` events to identify concurrent data-page I/O.
The WAL counters and PostgreSQL 16 checkpoint counters are cumulative across
the Docker test cluster. Timing is enabled only for the disposable database.
The checkpoint array lists timed and requested checkpoints, checkpoint buffers,
backend buffers, backend fsync calls and the reset timestamp. Keep the service
otherwise idle. These diagnostics leave fsync and commit durability unchanged.

Compare the first session with subsequent sessions, including step zero
separately from warm p95. A PostgreSQL shared-buffer read can be served
from the OS cache. Compare I/O timings and device counters before concluding
the disk is saturated. These profiled runs include instrumentation overhead
and are separate from the release latency measurement.

### Short storage comparison

For an additional storage and CPU stress check, run
`python -m scripts.docker_db dimensions` separately. Allow several GiB of free
Docker storage for JSON vectors, write-ahead logs and temporary files. This
uses 65 deterministic dense vectors at each of 768 and 1,024 dimensions.
At 1k, 10k and 100k passages it checks one first query, one changed vector
and one immediate repeat. Read the per-request observations in the printed
`.novelos-db/dimensions-*.jsonl` file. Relation size includes indexes, large
values and any old row versions from fixture setup. Three observations per
combination are a sensitivity check only. They cannot establish a tail
percentile or model quality.

The same command writes a sibling `.comparison.json` file. A temporary
table contains identical synthetic data in JSON and native pgvector columns.
The first pair measures initial scans. The next four pairs alternate execution
order and require identical top-120 IDs and cosine distances. This isolates
representation cost at 10k rows and 768 dimensions. It excludes authorization,
fingerprint joins, duplicate grouping and response assembly, so compare these
timings only with each other.

## Compose (two services)

```bash
cp .env.example .env              # add keys, or add connections in the studio later
docker compose up --build         # studio: http://localhost:3000, API: http://localhost:8000
```

- `api` runs uvicorn; `web` runs the Next standalone server and proxies `/api` to `http://api:8000`.
- The `novel-data` volume holds `/app/data` (SQLite database and media). Back it up, or use
  the studio's `.novelos.zip` export.
- Ports: `NOVEL_OS_WEB_PORT` and `NOVEL_OS_API_PORT` change the host side.
- Healthchecks: `GET /api/health` (api) and `GET /healthz` (web, answers without the API); `web` waits for a healthy `api`.
- Both services run as non-root users (uid 10001 for the API, 1000 for the web).

### Postgres

```bash
NOVEL_OS_DATABASE_URL=postgresql+psycopg://novel:novel@postgres:5432/novel_os \
  docker compose --profile postgres up --build
```

`psycopg[binary]` is installed in the image. Migrations run on API startup. Start the `postgres`
service first (or rerun `up`) if the API starts before the database accepts connections.

### PostgreSQL 16 with pgvector

For a **new** persistent installation, use a PostgreSQL 16 server with pgvector
installed, and have its administrator run [the extension setup](../scripts/enable_pgvector.sql)
once in the intended database. The existing `postgres:16-alpine` profile does not
bundle the extension. Keep its data volume separate. The application uses the
existing psycopg driver and Alembic migrations. No startup hook creates or drops
the database-wide extension. SQLite and plain PostgreSQL still work for existing books.

For a disposable target see [the migration rehearsal](database-rehearsal.md).

### Optional cloud providers

The base image has no AWS, Google Cloud or Azure SDKs. They are imported only when a connection
uses that provider, so add the ones you need at build time:

```bash
EXTRA_PIP="boto3 google-genai azure-identity" docker compose build api
# same packages as the pyproject extras: pip install "novel-os[aws,gcp,azure]"
```

### Research browser

```bash
WITH_BROWSER=1 docker compose build api     # installs Playwright + headless Chromium (~400 MB)
```

## One container

Each release is published as `ghcr.io/mrigankad/novelos:<version>` for amd64 and arm64:

```bash
docker run -p 127.0.0.1:3000:3000 -v novel-data:/app/data \
  -e NOVEL_OS_PASSWORD=choose-one ghcr.io/mrigankad/novelos:0.0.1
```

The password is required: inside a container the server can't tell who is calling, so it won't start
without one. To update, pull the new version and run it with the same volume, after a backup.

To build the image yourself:

```bash
docker build -t novel-os .                  # target "all": uvicorn + node under scripts/supervise.py
docker build --target api -t novel-os-api . # API only, with the same non-root, slim runtime
docker run -p 127.0.0.1:3000:3000 -v novel-data:/app/data -e NOVEL_OS_PASSWORD=choose-one novel-os
```

## Notes

- The API URL the studio proxies to is fixed when the web image is built (Next resolves rewrites
  at build time); compose passes `NOVEL_OS_API_URL=http://api:8000` as a build arg.
- If you open the studio on a host other than `localhost:3000`, set `NOVEL_OS_CORS_ORIGINS`
  (only needed for direct browser calls to the API; the proxy is same-origin).
- The containers have no auth. Don't expose them to the internet without a reverse proxy that adds it.

## Access

The studio has no accounts. By default compose publishes both ports on `127.0.0.1`, so only this
computer can reach it. To write from another device, set a password and bind to all interfaces:

```
NOVEL_OS_PASSWORD=choose-one NOVEL_OS_BIND=0.0.0.0 docker compose up
```

Beta-reader links (`/read/...`) never need the password.

Three variables control where the server listens and which names it answers to:

| Variable | Where it is read | What it does |
|---|---|---|
| `NOVEL_OS_PUBLISH_ADDRESS` | API startup (`auth.check_bind`) | The host address the port is published on. Compose sets it from `NOVEL_OS_BIND`. When it is set, it decides whether the server may start without a password: a loopback address is fine, any other address needs `NOVEL_OS_PASSWORD`. |
| `NOVEL_OS_BIND_HOST` | API startup, when `NOVEL_OS_PUBLISH_ADDRESS` is not set | The address the server itself was started on (`0.0.0.0` inside the image, `127.0.0.1` by default). Used by the same check. |
| `NOVEL_OS_ALLOWED_HOSTS` | The studio API in local-only mode, and MCP HTTP mode (`python -m server.mcp_server --http`) | A comma-separated list of extra host names or addresses to accept in the `Host` and `Origin` headers, for example `studio.lan,192.168.1.20`. |

For the MCP HTTP server, loopback names are always accepted, and so is the bind address when it is
a concrete address. A wildcard bind (`0.0.0.0` or `::`) also accepts this machine's own host name
and its interface addresses, so a client on the LAN that types the machine's name or IP gets in.
A name that only resolves to the machine (for example a DNS rebinding target) is refused unless it
is listed in `NOVEL_OS_ALLOWED_HOSTS`. The MCP server still requires `NOVEL_OS_MCP_TOKEN` on every
request.
