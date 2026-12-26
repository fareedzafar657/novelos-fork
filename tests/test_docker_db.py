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
