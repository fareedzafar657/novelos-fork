"""A fresh database per test (see tests/conftest.py), and a TestClient on the real app."""

import pytest
from fastapi.testclient import TestClient


@pytest.fixture
def client(isolated_database, monkeypatch):
    # TestClient's peer is "testclient", not loopback; access control has its own tests.
    monkeypatch.setenv("NOVEL_OS_LOCAL_ONLY", "0")
    monkeypatch.delenv("NOVEL_OS_PASSWORD", raising=False)
    from server import db
    db.reset_engine()
    from server.main import create_app
    with TestClient(create_app()) as c:
        yield c
    db.reset_engine()


@pytest.fixture
def project(client):
    return client.post("/api/projects", json={"title": "The Glass Orchard", "genre": "Literary"}).json()


@pytest.fixture
def permit_stub(client):
    """Explicitly authorize only the named mock transports in this isolated database."""
    def permit(scope, *routes):
        body = {"revision": 0, "limits": [{"period": "day", "amount": 10000}], "grants": [
            {"provider": pid, "operation": op, "background": bg, "manuscript": True,
             "source": True, "fixed": 1} for pid, op, bg in routes]}
        client.put("/api/settings/usage/" + scope, json=body).raise_for_status()
    return permit
