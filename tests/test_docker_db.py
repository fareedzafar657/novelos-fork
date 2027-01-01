"""Docker lifecycle guardrails, without requiring a daemon."""

from types import SimpleNamespace

import pytest

from scripts import docker_db as db


def test_local_credentials_and_endpoints(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "LOCAL", tmp_path)
    monkeypatch.setattr(db, "run", lambda *a, **kw: SimpleNamespace(stdout=""))
    monkeypatch.setenv("PGHOSTADDR", "192.0.2.1")
    monkeypatch.setenv("NOVEL_OS_DATABASE_URL", "live")
    monkeypatch.setenv("NOVEL_OS_TEST_DATABASE_URL", "live")
    db.credentials()
    original = {path: path.read_bytes() for path in tmp_path.iterdir()}
    assert len(set(original.values())) == 4
    assert all(len(value) == 64 and value == value.strip() for value in original.values())
    db.credentials()
    assert all(path.read_bytes() == value for path, value in original.items())
    dev = db.client_env("dev")
    test = db.client_env("test")
    assert "PGHOSTADDR" not in dev and "PGHOSTADDR" not in test
    assert "NOVEL_OS_TEST_DATABASE_URL" not in dev
    assert dev["NOVEL_OS_DATABASE_URL"].endswith("@127.0.0.1:55433/novel_os_dev")
    assert test["NOVEL_OS_TEST_DATABASE_URL"] == test["NOVEL_OS_DATABASE_URL"]
    assert test["NOVEL_OS_DATABASE_URL"].endswith("@127.0.0.1:55434/novel_os_test")
    (tmp_path / "dev_app").write_bytes(original[tmp_path / "dev_app"] + b"\r\n")
    with pytest.raises(SystemExit, match="invalid"):
        db.credentials()


def test_missing_secrets_with_persistent_data(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "LOCAL", tmp_path)
    monkeypatch.setattr(db, "run", lambda *a, **kw: SimpleNamespace(stdout=db.PROJECT + "_testing"))
    with pytest.raises(SystemExit, match="Existing volumes"):
        db.credentials()
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize("fail_at", ["createdb", "pg_restore"])
def test_failed_restore_never_drops_existing_database(tmp_path, monkeypatch, fail_at):
    calls = []

    def fake_dev(*args, **kwargs):
        calls.append(args)
        if args[0] == fail_at:
            raise RuntimeError

    monkeypatch.setattr(db, "LOCAL", tmp_path)
    monkeypatch.setattr(db, "dev", fake_dev)
    monkeypatch.setattr(db, "fingerprint", lambda name: "head")
    with pytest.raises(RuntimeError):
        db.backup()
    scratch = calls[1][-1]
    assert scratch.startswith("novel_verify_")
    assert [call[-1] for call in calls if call[0] == "dropdb"] == ([scratch] if fail_at == "pg_restore" else [])
    assert not list((tmp_path / "backups").glob("*.dump"))


def test_interrupted_dump_preserves_previous_archive(tmp_path, monkeypatch):
    monkeypatch.setattr(db, "LOCAL", tmp_path)
    monkeypatch.setattr(db, "fingerprint", lambda name: "head")
    directory = tmp_path / "backups"
    directory.mkdir()
    good = directory / "previous.dump"
    good.write_bytes(b"complete")

    def interrupt(command, *args, stdout):
        assert command == "pg_dump"
        stdout.write(b"incomplete")
        raise InterruptedError

    monkeypatch.setattr(db, "dev", interrupt)
    with pytest.raises(InterruptedError):
        db.backup()
    assert list(directory.glob("*.dump")) == [good]
    assert good.read_bytes() == b"complete"


@pytest.mark.parametrize("command", ["drill", "latency", "dimensions", "lexical", "indexing", "latency --dimension 768"])
def test_drill_cannot_target_development(tmp_path, monkeypatch, command):
    monkeypatch.setattr(db, "LOCAL", tmp_path)
    (tmp_path / "test_app").write_text("synthetic")
    monkeypatch.setattr(db.sys, "argv", ["docker_db", *command.split()])
    command = command.split()[0]
    monkeypatch.setattr(db, "compose", lambda *args, **kw: SimpleNamespace(stdout="127.0.0.1:55433"))
    calls = []
    monkeypatch.setattr(db, "run", lambda *a, **kw: calls.append(kw["env"]))
    with pytest.raises(SystemExit, match="Unexpected database endpoint"):
        db.main()
    assert not calls
    monkeypatch.setattr(db, "compose", lambda *args, **kw: SimpleNamespace(stdout="127.0.0.1:55434"))
    db.main()
    assert calls[0]["NOVEL_OS_DATABASE_URL"].endswith(":55434/novel_os_test")
    if command != "drill":
        report = "latency" if command == "lexical" else command
        assert calls[0][f"NOVEL_OS_{report.upper()}_REPORT"] == str(next(tmp_path.glob(f"{command}-*.jsonl")))
        assert (calls[0].get("NOVEL_OS_LEXICAL_ONLY") == "1") == (command == "lexical")
        assert calls[0].get("NOVEL_OS_LATENCY_DIMENSION") == ("768" if "--dimension" in db.sys.argv else None)
        assert calls[0]["NOVEL_OS_LLM"] == "fake"
    else:
        assert calls[0]["NOVEL_OS_DOCKER_DRILL"] == "1"


@pytest.mark.parametrize("extra", [[], ["--contention"], ["--adaptive"]])
def test_profile_database_is_disposable_even_on_failure(tmp_path, monkeypatch, extra):
    monkeypatch.setattr(db, "LOCAL", tmp_path)
    (tmp_path / "test_app").write_text("synthetic")
    monkeypatch.setattr(db.sys, "argv", ["docker_db", "diagnose", "--analyze", *extra])
    commands = []
    port = 55433

    def compose(*args, **kwargs):
        if args[0] == "port":
            return SimpleNamespace(stdout=f"127.0.0.1:{port}")
        assert args[:3] == ("exec", "-T", "test")
        commands.append(args[3:])

    def interrupt(*args, env):
        name = env["NOVEL_OS_DIAGNOSTICS"]
        assert name.startswith("novel_os_diag_") and name == commands[0][-1]
        assert env["NOVEL_OS_ANALYZE_FIRST"] == "1"
        assert (env.get("NOVEL_OS_CONTENTION") == "1") == ("--contention" in extra)
        assert (env.get("NOVEL_OS_ADAPTIVE") == "1") == ("--adaptive" in extra)
        assert env["NOVEL_OS_TEST_DATABASE_URL"] == env["NOVEL_OS_DATABASE_URL"]
        assert env["NOVEL_OS_DATABASE_URL"].endswith(":55434/" + name)
        assert env["NOVEL_OS_LLM"] == "fake" and env["NOVEL_OS_NO_EMBED"] == "1"
        raise InterruptedError

    monkeypatch.setattr(db, "compose", compose)
    monkeypatch.setattr(db, "run", interrupt)
    with pytest.raises(SystemExit, match="Unexpected database endpoint"):
        db.main()
    assert not commands
    port = 55434
    with pytest.raises(InterruptedError):
        db.main()
    assert [cmd[0] for cmd in commands] == ["createdb", "psql", "dropdb"]
    assert commands[-1][-1] == commands[0][-1]


@pytest.mark.parametrize("args", [
    ["indexing", "--contention"], ["indexing", "--adaptive"], ["diagnose", "--adaptive", "--contention"],
])
def test_contention_requires_disposable_diagnostics(monkeypatch, args):
    monkeypatch.setattr(db.sys, "argv", ["docker_db", *args])
    with pytest.raises(SystemExit) as exc:
        db.main()
    assert exc.value.code == 2


@pytest.mark.parametrize("args", [["accuracy"], ["accuracy", "--encoder", "remote"],
                                  ["test", "--encoder", "qwen3-embedding:0.6b"]])
def test_accuracy_requires_explicit_local_profile(monkeypatch, args):
    monkeypatch.setattr(db.sys, "argv", ["docker_db", *args])
    with pytest.raises(SystemExit) as exc:
        db.main()
    assert exc.value.code == 2


def test_accuracy_rejects_development_port(monkeypatch):
    monkeypatch.setattr(db.sys, "argv", ["docker_db", "accuracy", "--encoder", "qwen3-embedding:0.6b"])
    monkeypatch.setattr(db, "compose", lambda *a, **kw: SimpleNamespace(stdout="127.0.0.1:55433"))
    with pytest.raises(SystemExit, match="Unexpected database endpoint"):
        db.main()
