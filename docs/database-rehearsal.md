# Preview and rehearse a NovelOS database upgrade

Run these commands from the repository root. Use synthetic data or an authorized,
consistent SQLite backup with a matching copy of the media directory. Supply a
closed snapshot created through SQLite backup tooling. Copying only the main
file from a running WAL database can omit committed changes.

## Inspect without a target

```powershell
python -m server.services.migration_preview .\snapshot\novel_os.db --media .\snapshot\media
```

This opens the explicit file read-only and never opens the app database by
default. The report includes the revision, counts, ownership warnings and
media paths relative to the supplied root. Protect the report like other local
metadata. Images are checked by size and SHA-256, audio by size and stored
filename under each project's audio directory. Files are neither copied nor
rewritten. Verify paths and the expected project count before proceeding.

Blockers produce exit status 1. An invalid invocation or failed rehearsal
returns 2. Use a separate copy for any required Alembic upgrade before retrying.
An unversioned database needs its own legacy startup rehearsal on a copy.

## Disposable PostgreSQL and pgvector

Use the existing PostgreSQL extra or install `psycopg[binary]>=3.1` alongside
the project requirements. These PowerShell commands generate a temporary
password and start only the isolated database on loopback.

```powershell
python -m pip install "psycopg[binary]>=3.1"
$env:NOVEL_OS_REHEARSAL_PASSWORD = python -c "import secrets; print(secrets.token_hex(24))"
docker compose -f compose.pgvector.yaml up -d --wait
$env:NOVEL_OS_REHEARSAL_URL = "postgresql+psycopg://rehearsal:$($env:NOVEL_OS_REHEARSAL_PASSWORD)@127.0.0.1:55432/novel_os_rehearsal"
python -m server.services.migration_preview .\snapshot\novel_os.db --media .\snapshot\media --rehearse
```

The database uses temporary storage and disappears on shutdown. If port 55432
is busy, set `NOVEL_OS_REHEARSAL_PORT` and use that port in the URL. For a
native disposable server, install pgvector and apply
[`scripts/enable_pgvector.sql`](../scripts/enable_pgvector.sql) as administrator
in the test database. The rehearsal role needs permission to create schemas and
use the extension in `public`. Only direct loopback psycopg URLs with database
name `novel_os_test` or `novel_os_rehearsal` and no query options are accepted.
Keep `NOVEL_OS_DATABASE_URL` and the live app configuration unchanged.

The rehearsal checks project-filtered cosine distance, runs Alembic inside
a new transaction-scoped schema, then compares counts and ordered content
digests for durable tables. IDs and project assignments stay intact. Runs and
scan caches are omitted, run references cleared, reader tokens regenerated,
stored provider keys blanked and audio paths reduced to filenames. The target
receives manuscript text and private records during this operation. Use only
a trusted disposable server. This is a compatibility check, not a backup.

Both success and failure roll back the schema and rows. Check for
`rolled_back: true` and the expected counts. No universe links, search indexes
or live switch are created. A future cutover needs a verified restore of both
data and files. After new writes, freeze changes and reconcile them before any
switch back. Downgrading to Alembic base would delete the application tables.

## Regression checks and shutdown

With development dependencies installed, run the integration tests against the
disposable database. The ordinary suite uses a fresh schema per test.

```powershell
$env:NOVEL_OS_TEST_DATABASE_URL = $env:NOVEL_OS_REHEARSAL_URL
$env:NOVEL_OS_TEST_PGVECTOR = "1"
python -m pytest tests/api/test_workspace_upgrade.py tests/api/test_migrations.py tests/api/test_migration_roundtrip.py
docker compose -f compose.pgvector.yaml down
Remove-Item Env:NOVEL_OS_TEST_DATABASE_URL, Env:NOVEL_OS_TEST_PGVECTOR, Env:NOVEL_OS_REHEARSAL_URL, Env:NOVEL_OS_REHEARSAL_PASSWORD
```

With both test variables unset, repeat the pytest command for SQLite. The
pgvector-only check skips in that configuration.
