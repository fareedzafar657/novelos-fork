"""Local PostgreSQL lifecycle. Never use the running studio's settings or database."""

import argparse
import os
import re
import secrets
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
LOCAL = ROOT / ".novelos-db"
PROJECT = "novelos-database"
PORTS = {"dev": 55433, "test": 55434}
SUITE = [
    "tests/api/test_hybrid_search.py",
    "tests/api/test_finding_scope.py",
    "tests/api/test_writing_modes.py",
    "tests/api/test_director.py",
    "tests/api/test_span_origins.py",
    "tests/api/test_manuscript_review.py",
    "tests/api/test_profile_versions.py",
    "tests/api/test_narrative_merge.py",
    "tests/api/test_branch_impact.py",
    "tests/continuity/test_character_state.py",
    "tests/continuity/test_world_events.py",
    "tests/api/test_reference_boundaries.py",
    "tests/api/test_workspace_upgrade.py",
    "tests/api/test_workspace_release.py",
    "tests/api/test_migration_roundtrip.py",
    "tests/api/test_migrations.py",
    "tests/api/test_recovery.py",
]


def run(*args, **kwargs):
    return subprocess.run(args, cwd=ROOT, check=True, **kwargs)


def compose(*args, **kwargs):
    env = {k: v for k, v in os.environ.items() if not k.startswith("COMPOSE_")}
    env["COMPOSE_DISABLE_ENV_FILE"] = "1"
    return run("docker", "compose", "-p", PROJECT, "-f", "compose.database.yaml", *args, env=env, **kwargs)


def credentials():
    LOCAL.mkdir(mode=0o700, exist_ok=True)
    paths = [LOCAL / f"{service}_{role}" for service in PORTS for role in ("admin", "app")]
    if not any(path.exists() for path in paths):
        volumes = run("docker", "volume", "ls", "-q", stdout=subprocess.PIPE, text=True)
        if any(name.startswith(PROJECT + "_") for name in volumes.stdout.splitlines()):
            raise SystemExit("Existing volumes found. Recover the original .novelos-db credentials.")
        for path in paths:
            # The container postgres user must read the mounted file through /run/secrets.
            with path.open("x", encoding="ascii") as stream:
                stream.write(secrets.token_hex(32))
            if os.name == "posix":
                path.chmod(0o644)
    for path in paths:
        if not path.is_file() or not re.fullmatch("[0-9a-f]{64}", path.read_text()):
            raise SystemExit(f"Recover the missing or invalid secret at {path}")


def client_env(service):
    port = PORTS[service]
    password = (LOCAL / f"{service}_app").read_text().strip()
    url = f"postgresql+psycopg://novel_{service}:{password}@127.0.0.1:{port}/novel_os_{service}"
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("PG", "NOVEL_OS_"))}
    env.update(NOVEL_OS_DATABASE_URL=url, NOVEL_OS_DATA_DIR=str(LOCAL / f"{service}-data"), PYTHON_DOTENV_DISABLED="1")
    if service == "test":
        env.update(
            NOVEL_OS_TEST_DATABASE_URL=url, NOVEL_OS_TEST_PGVECTOR="1", NOVEL_OS_NO_EMBED="1", NOVEL_OS_LLM="fake"
        )
    return env


def dev(*args, **kwargs):
    return compose("exec", "-T", "dev", *args, **kwargs)


def fingerprint(database):
    sql = """
        SELECT version_num FROM public.alembic_version;
        SELECT extversion FROM pg_extension WHERE extname='vector';
        SELECT count(*) FROM pg_tables WHERE schemaname='public';
        SELECT count(*) FROM public.project;
        SELECT count(*) FROM public.chapter;
        SELECT '[1,0]'::public.vector <=> '[0,1]'::public.vector;
    """
    return dev(
        "psql",
        "-X",
        "-U",
        "postgres",
        "-d",
        database,
        "-v",
        "ON_ERROR_STOP=1",
        "-Atqc",
        sql,
        stdout=subprocess.PIPE,
        text=True,
    ).stdout.strip()


def backup():
    source = "novel_os_dev"
    expected = fingerprint(source)
    directory = LOCAL / "backups"
    directory.mkdir(mode=0o700, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")
    archive = directory / f"dev-{stamp}.dump"
    partial = archive.with_suffix(".partial")
    with partial.open("xb") as stream:
        dev("pg_dump", "-U", "postgres", "-Fc", "-d", source, stdout=stream)
    scratch = "novel_verify_" + secrets.token_hex(12)
    dev("createdb", "-U", "postgres", scratch)
    try:
        with partial.open("rb") as stream:
            dev("pg_restore", "-U", "postgres", "--exit-on-error", "-d", scratch, stdin=stream)
        if fingerprint(scratch) != expected:
            raise SystemExit("Restore check failed. Keep development writes paused and retry.")
    finally:
        dev("dropdb", "-U", "postgres", scratch)
    partial.rename(archive)
    print(f"Verified restore of {archive}")


def diagnose(env, analyze):
    """Enable profiling only for new connections to a throwaway test database."""
    name = "novel_os_diag_" + secrets.token_hex(8)

    def admin(*args):
        compose("exec", "-T", "test", *args)

    admin("createdb", "-U", "postgres", "-T", "template0", name)
    try:
        settings = {
            "session_preload_libraries": "auto_explain",
            "track_io_timing": "on",
            "track_wal_io_timing": "on",
            "auto_explain.log_wal": "on",
            "auto_explain.log_format": "json",
            "auto_explain.log_level": "notice",
            "auto_explain.log_min_duration": "5ms",
            "auto_explain.log_parameter_max_length": "0",
            "auto_explain.log_analyze": "on",
            "auto_explain.log_buffers": "on",
            "auto_explain.log_timing": "off",
        }
        sql = [
            "CREATE EXTENSION vector",
            f"REVOKE CONNECT ON DATABASE {name} FROM PUBLIC",
            f"GRANT CONNECT, CREATE, TEMP ON DATABASE {name} TO novel_test",
            "GRANT USAGE, CREATE ON SCHEMA public TO novel_test",
            *(f"ALTER DATABASE {name} SET {key} = '{value}'" for key, value in settings.items()),
        ]
        admin("psql", "-X", "-U", "postgres", "-d", name, "-v", "ON_ERROR_STOP=1", "-c", ";".join(sql))
        for key in ("NOVEL_OS_DATABASE_URL", "NOVEL_OS_TEST_DATABASE_URL"):
            env[key] = env[key].rsplit("/", 1)[0] + "/" + name
        report = LOCAL / f"{name}.jsonl"
        report.touch(exist_ok=False)
        env.update(NOVEL_OS_INDEXING_REPORT=str(report), NOVEL_OS_DIAGNOSTICS=name,
                   NOVEL_OS_ANALYZE_FIRST=str(int(analyze)))
        print(f"Writing synthetic diagnostics to {report}", flush=True)
        run(sys.executable, "-m", "pytest", "-x", "-v", "-o", "addopts=", "--tb=short",
            "tests/api/test_retrieval_indexing.py", env=env)
    finally:
        admin("dropdb", "-U", "postgres", "--force", name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=[
        "up", "status", "stop", "migrate", "test", "backup", "drill", "latency", "dimensions", "lexical", "indexing", "diagnose", "accuracy", "citations",
    ])
    parser.add_argument("--dimension", type=int, choices=(768, 1024), help="Dense native latency fixture width")
    parser.add_argument("--encoder", choices=("paraphrase-multilingual:278m", "qwen3-embedding:0.6b"))
    parser.add_argument("--analyze", action="store_true", help="Refresh disposable fixture statistics before search")
    pairing = parser.add_mutually_exclusive_group()
    pairing.add_argument("--contention", action="store_true", help="Pair exact searches with and without staging writes")
    pairing.add_argument("--adaptive", action="store_true", help="Compare current pacing with bounded scan pauses")
    args = parser.parse_args()
    if bool(args.encoder) != (args.command == "accuracy"):
        parser.error("accuracy requires --encoder and only accuracy accepts it")
    if args.analyze and args.command != "diagnose":
        parser.error("--analyze requires diagnose")
    if (args.contention or args.adaptive) and args.command != "diagnose":
        parser.error("--contention and --adaptive require diagnose")
    command = args.command
    if args.dimension and command != "latency":
        parser.error("--dimension requires the latency command")
    if command == "up":
        credentials()
        compose("up", "-d", "--wait", "--wait-timeout", "150")
    elif command in ("status", "stop"):
        compose("ps" if command == "status" else "stop")
    elif command == "backup":
        backup()
    else:
        service = "dev" if command == "migrate" else "test"
        address = compose("port", service, "5432", stdout=subprocess.PIPE, text=True)
        if address.stdout.strip() != f"127.0.0.1:{PORTS[service]}":
            raise SystemExit("Unexpected database endpoint. Check the local Docker stack.")
        env = client_env(service)
        if command == "citations":
            env["NOVEL_OS_LIVE_CITATIONS"] = "1"
            run(sys.executable, "-m", "pytest", "-s", "-v", "-o", "addopts=", "--tb=short",
                "tests/api/test_live_citations.py", env=env)
        elif command == "accuracy":
            report = LOCAL / f"accuracy-{secrets.token_hex(8)}.jsonl"
            env.update(NOVEL_OS_ACCURACY_REPORT=str(report), NOVEL_OS_ACCURACY_ENCODER=args.encoder)
            print(f"Writing synthetic accuracy results to {report}", flush=True)
            run(sys.executable, "-m", "pytest", "-x", "-v", "-o", "addopts=", "--tb=short",
                "tests/api/test_retrieval_accuracy.py", env=env)
        elif command == "diagnose":
            if args.contention:
                env["NOVEL_OS_CONTENTION"] = "1"
            if args.adaptive:
                env["NOVEL_OS_ADAPTIVE"] = "1"
            diagnose(env, args.analyze)
        elif command in ("latency", "dimensions", "lexical", "indexing"):
            label = command
            if args.dimension:
                env["NOVEL_OS_LATENCY_DIMENSION"] = str(args.dimension)
                label += f"-{args.dimension}"
            report = LOCAL / datetime.now(timezone.utc).strftime(f"{label}-%Y%m%d-%H%M%S.jsonl")
            report.touch(exist_ok=False)
            if command == "lexical":
                env["NOVEL_OS_LEXICAL_ONLY"] = "1"
                command = "latency"
            env[f"NOVEL_OS_{command.upper()}_REPORT"] = str(report)
            print(f"Writing synthetic measurements to {report}", flush=True)
            run(sys.executable, "-m", "pytest", "-x", "-v", "-o", "addopts=", "--tb=short",
                f"tests/api/test_retrieval_{command}.py", env=env)
        elif command == "drill":
            env["NOVEL_OS_DOCKER_DRILL"] = "1"
            run(
                sys.executable, "-m", "pytest", "-q", "-o", "addopts=", "-o", "junit_family=legacy",
                "--tb=short", "--junitxml=" + str(LOCAL / "drill.xml"),
                "tests/api/test_docker_recovery.py", "tests/api/test_retrieval_scale.py",
                env=env,
            )
        elif command == "test":
            run(
                sys.executable,
                "-m",
                "pytest",
                "-q",
                "-o",
                "addopts=",
                "--tb=short",
                "--disable-warnings",
                *SUITE,
                env=env,
            )
        else:
            run(sys.executable, "-m", "alembic", "upgrade", "head", env=env)


if __name__ == "__main__":
    main()
