"""Synthetic gate packets never certify the actual product."""

import json

import pytest

from scripts.eval import cli
from scripts.eval.suites import workspace as ws


@pytest.fixture
def evidence(tmp_path, monkeypatch):
    monkeypatch.setattr(ws, "candidate", lambda: "candidate")
    (tmp_path / "local").write_bytes(b"synthetic")
    records = {}
    cases = []
    specs = []
    for _, tests, browsers, items in ws.ROWS.values():
        cases.extend(f'<testcase name="test_{t}"/>' for t in tests.split())
        specs.extend(f'<testcase classname="{b}.spec.ts" name="browser"/>' for b in browsers.split())
        for key in items.split():
            records[key] = {
                "expected": "e",
                "observed": "o",
                "fixture": "1",
                "reviewer": "tester",
                "artifact": "local",
                "sha256": ws.sha(b"synthetic"),
                "date": "today",
                "kind": "live" if key.endswith("-live") else "human",
                "simulated": False,
                "provider": key.split("-")[0] + "_cli",
                "authorization": "synthetic-test-only",
                "model": "model",
                "result": "pass",
            }
    manifest = {
        "candidate": "candidate",
        "fixture": "v1",
        "environment": "test",
        "tested_at": "today",
        "reviewer": "tester",
        "observations": records,
        "open_defects": [],
        "database": "docker-pgvector",
        "browser_provider": "fake",
    }
    for name, rows in (("docker", cases), ("browser", specs)):
        data = ("<testsuite>" + "".join(rows) + "</testsuite>").encode()
        (tmp_path / (name + ".xml")).write_bytes(data)
        manifest[name + "_sha256"] = ws.sha(data)
    return manifest


def check(folder, data):
    (folder / "evidence.json").write_text(json.dumps(data), encoding="utf8")
    return ws.packet(folder)["summary"]


def test_decision_is_explicit_and_bound_to_candidate_and_packet(tmp_path, evidence):
    summary = check(tmp_path, evidence)
    assert summary["decision"] == "awaiting explicit review"
    approval = {
        "decision": "approve",
        "evidence_id": summary["evidence_id"],
        "reviewer": "tester",
        "date": "today",
        "reason": "scenario",
    }
    (tmp_path / "decision.json").write_text(json.dumps(approval), encoding="utf8")
    assert check(tmp_path, evidence)["decision"] == "approved"
    evidence["fixture"] = "changed"
    assert check(tmp_path, evidence)["decision"] == "awaiting explicit review"
    evidence["candidate"] = "old"
    assert check(tmp_path, evidence)["decision"] == "pending"


@pytest.mark.parametrize("category", sorted(ws.CRITICAL))
def test_critical_overrides_missing_evidence(tmp_path, evidence, category):
    evidence["open_defects"] = [{"category": category}]
    (tmp_path / "browser.xml").unlink()
    assert check(tmp_path, evidence)["decision"] == "blocked"


def test_automated_or_unverified_observations_do_not_count(tmp_path, evidence):
    for key, patch in (
        ("codex-live", {"provider": "stub"}),
        ("claude-live", {"simulated": True}),
        ("vision-live", {"authorization": ""}),
        ("blind-review", {"kind": "measured"}),
    ):
        row = evidence["observations"][key]
        original = row.copy()
        row.update(patch)
        assert check(tmp_path, evidence)["decision"] == "pending"
        row.update(original)
    evidence["observations"].pop("ocr-live")
    assert check(tmp_path, evidence)["decision"] == "pending"


@pytest.mark.parametrize("status", ["failure", "error", "skipped"])
def test_junit_gaps_and_tampering(tmp_path, evidence, status):
    path = tmp_path / "docker.xml"
    path.write_bytes(
        path.read_bytes().replace(
            b"</testsuite>", f'<testcase name="extra"><{status}/></testcase></testsuite>'.encode()
        )
    )
    assert check(tmp_path, evidence)["decision"] == "pending"
    evidence["docker_sha256"] = ws.sha(path.read_bytes())
    assert check(tmp_path, evidence)["decision"] == "pending"


def test_cli_withholds_release_and_never_calls_live_route(tmp_path, evidence):
    args = ["--suite", "workspace", "--provider", "stub", "--out", str(tmp_path / "out"), "--require-release"]
    assert cli.main(args) == 2
    args += ["--workspace-evidence", str(tmp_path)]
    assert cli.main(args) == 1
    check(tmp_path, evidence)
    assert cli.main(args) == 2
    with pytest.raises(SystemExit):
        cli.main([*args, "--suite", "all"])


def test_failed_fixture_restores_settings(monkeypatch):
    import os
    from pathlib import Path

    from scripts.eval.isolation import isolated_data_dir

    monkeypatch.setenv("NOVEL_OS_DATABASE_URL", "unavailable")
    monkeypatch.setenv("NOVEL_OS_TEST_DATABASE_URL", "also-unavailable")
    with pytest.raises(RuntimeError, match="aborted"), isolated_data_dir() as folder:
        assert "NOVEL_OS_DATABASE_URL" not in os.environ
        assert "NOVEL_OS_TEST_DATABASE_URL" not in os.environ
        assert Path(folder).is_dir()
        raise RuntimeError("aborted")
    assert not Path(folder).exists()
    assert os.environ["NOVEL_OS_DATABASE_URL"] == "unavailable"
    assert os.environ["NOVEL_OS_TEST_DATABASE_URL"] == "also-unavailable"


def test_missing_proof_and_truncated_reports_cannot_clear_release(tmp_path, evidence):
    (tmp_path / "local").unlink()
    assert check(tmp_path, evidence)["decision"] == "pending"
    assert ws.parse_tests(b'<testsuite tests="2"><testcase name="test_one"/></testsuite>', False)[1]["incomplete"]
    with pytest.raises(ValueError):
        ws.parse_tests(b"<testsuite>", False)


@pytest.mark.parametrize("counter", ["errors", "failures", "skipped", "disabled"])
def test_aggregate_only_gap_prevents_approval(tmp_path, evidence, counter):
    path = tmp_path / "browser.xml"
    data = f'<testsuites {counter}="1">'.encode() + path.read_bytes() + b"</testsuites>"
    path.write_bytes(data)
    evidence["browser_sha256"] = ws.sha(data)
    assert check(tmp_path, evidence)["decision"] == "pending"


@pytest.mark.parametrize("status", ["failed", "error", "skipped", "interrupted", "unknown"])
def test_nonpassing_status_cannot_supply_required_case(tmp_path, evidence, status):
    path = tmp_path / "docker.xml"
    data = path.read_bytes().replace(b"<testcase ", f'<testcase status="{status}" '.encode(), 1)
    path.write_bytes(data)
    evidence["docker_sha256"] = ws.sha(data)
    assert check(tmp_path, evidence)["decision"] == "pending"


def test_simulated_human_review_and_replaced_proof_are_withheld(tmp_path, evidence):
    row = evidence["observations"]["privacy-review"]
    row["simulated"] = True
    assert check(tmp_path, evidence)["decision"] == "pending"
    row["simulated"] = False
    (tmp_path / "local").write_bytes(b"changed")
    assert check(tmp_path, evidence)["decision"] == "pending"
