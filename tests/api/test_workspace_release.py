"""R1 parity across fresh and legacy application startup on isolated storage."""

import pytest
from alembic import command
from fastapi.testclient import TestClient
from test_revision_writes import guard
from test_workspace_upgrade import PRE_CACHE, _seed

from server import db
from server.main import create_app

ORIGINAL = "Mira saw \u96ea."


@pytest.mark.parametrize("legacy", [False, True], ids=["fresh", "upgraded"])
def test_release_parity(isolated_database, monkeypatch, legacy):
    monkeypatch.setenv("NOVEL_OS_LOCAL_ONLY", "0")
    monkeypatch.setenv("NOVEL_OS_LLM", "fake")
    monkeypatch.delenv("NOVEL_OS_PASSWORD", raising=False)
    db.reset_engine()
    try:
        if legacy:
            cfg = db._alembic_config()
            with db.engine().begin() as conn:
                cfg.attributes["connection"] = conn
                command.upgrade(cfg, PRE_CACHE)
                _seed(conn)
            db.reset_engine()
        with TestClient(create_app()) as client:
            pid = "book" if legacy else client.post("/api/projects", json={"title": "Winter"}).json()["id"]
            root = "/api/projects/" + pid
            url = root + "/chapters/1"
            if not legacy:
                client.post(root + "/chapters", json={"text": ORIGINAL}).raise_for_status()
            assert client.get(root).json()["universe"] is None
            old = client.get(url).json()
            assert old["text"] == ORIGINAL
            if legacy:
                assert old["id"] == "first"
            payload = {**guard(old, "r1-save"), "text": ORIGINAL + " At dawn."}
            saved = client.patch(url, json=payload).json()
            assert saved["revision"] == old["revision"] + 1
            assert client.patch(url, json=payload).json()["revision"] == saved["revision"]
            assert (
                client.patch(url, json={**payload, "operation_id": "r1-late", "text": "lost"}).status_code
                == 409
            )
            report = client.post(root + "/manuscript-review/run", json={"trigger": "manual"}).json()
            assert len(report["checks"]) == 7
            assert all(not check["failed"] for check in report["checks"].values())
        db.reset_engine()
        with TestClient(create_app()) as reopened:
            current = reopened.get(url).json()
            assert current["id"] == old["id"]
            assert current["revision"] == saved["revision"]
            assert current["text"] == payload["text"]
            assert reopened.get(root + "/manuscript-review").json()["report"] == report
    finally:
        db.reset_engine()
