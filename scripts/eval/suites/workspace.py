"""R1 evidence reconciliation. No DB, model, or release operation is performed here."""

from __future__ import annotations

import hashlib
import json
import subprocess
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[3]

# A passing smoke test is a prerequisite. Additional independent observations are mandatory.
# Each row contains its label, required pytest cases, browser specs and review records.
ROWS = {
    "libraries": (
        "M1b · Universe management",
        "preview_link_reverse_and_reject_crossover decisions_and_immutable_project_pin",
        "44-universes 45-schema 46-universe-rules workspace-release",
        "template-review",
    ),
    "intake": (
        "M2 · Source intake",
        "source_readers[.txt] source_readers[.md] source_readers[.docx] source_readers[.epub] "
        "source_readers[.png] source_readers[.cbr] comic_order_paths_and_unavailable_decoder pdf_text_and_scan "
        "table_context[.csv] table_context[.tsv] table_context[.xlsx] retry_and_limits wiki_confirmed_and_pinned",
        "47-sources 48-source-formats",
        "format-matrix bulk-retry wiki-live",
    ),
    "visual": (
        "M2a · Visual analysis",
        "order_and_correction_chain",
        "49-visual-review",
        "panel-review vision-live image-search",
    ),
    "languages": (
        "M2a · English and Japanese",
        "bidirectional_qualifiers languages_projects_samples_reset_and_compare",
        "50-languages",
        "ocr-live translation-live bilingual-review",
    ),
    "writing": (
        "M4a · Writing modes",
        "modes_and_protected_revision order_checkpoint_and_retry w1_preview_is_ephemeral_and_same_detection",
        "writing-modes director authorship",
        "six-mode-review",
    ),
    "world": (
        "M5 · Character, time and powers",
        "noon_closure_after_rest capability_history directed_history_and_recovery",
        "timeline perspectives",
        "flashback-review power-review",
    ),
    "branches": (
        "M5a · Branching and merge",
        "detour_and_independent_training source_revision_expires_and_full_undo failure_rolls_back_entire_group",
        "branches merges",
        "branch-export",
    ),
    "voice": (
        "M6 · Voice and continuity",
        "voices_and_blind_preference w1_preview_is_ephemeral_and_same_detection",
        "manuscript-review profiles",
        "blind-review branch-review",
    ),
    "integrity": (
        "M1a, M3, M4 · Release integrity",
        "release_parity[fresh] release_parity[upgraded] origin_neutral_review_and_offset_guard release_correction "
        "broken_evidence_pass_cannot_report_success fresh_database_is_at_head models_match_migrations populated_upgrade_rollback_and_retry "
        "real_pgvector_rehearsal_and_interrupted_rollback round_trip_into_fresh_database "
        "save_replay_reorder_and_rich_restore retirement_cannot_convert_private_memory_to_shared "
        "pilot no_reference_prose_in_normal_surfaces compare_and_incremental scoped_fallback_and_content_change "
        "catalog_has_explicit_capabilities every_adapter_routes_completion_and_stream[codex_cli] "
        "every_adapter_routes_completion_and_stream[claude_cli] pilot_questions_and_passages",
        "00-first-run-import 10-studio-flow 15-find-replace 20-beta-reader 20-chapter-recovery 30-disclosure "
        "40-task-routing 41-usage 42-recovery 43-workspace-setup 51-claims 52-story 53-hybrid evidence reference-shelf workspace-release",
        "clean-install restored-install privacy-review publication-review m4-demo hardware "
        "regressions retrieval-accuracy hallucinations embeddings-live codex-live claude-live provider-matrix ai-review",
    ),
}
CRITICAL = {"data-loss", "unauthorized-disclosure", "destructive-change"}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def candidate() -> str:
    """Fingerprint actual runtime inputs without reading untracked workspaces or credentials."""
    paths = (
        subprocess.check_output(
            [
                "git",
                "ls-files",
                "-z",
                "--",
                "server",
                "scripts/eval",
                "tests/api",
                "tests/continuity",
                "tests/eval",
                "web/e2e",
                "core",
                "novel_os",
                "migrations",
                "web/app",
                "web/components",
                "web/lib",
                "web/package.json",
                "web/package-lock.json",
                "agents",
                "pyproject.toml",
                "compose.database.yaml",
            ],
            cwd=ROOT,
        )
        .decode()
        .split("\0")
    )
    files = [(p, sha((ROOT / p).read_bytes())) for p in paths if p]
    if not files:
        raise ValueError("No tracked candidate files")
    return sha(json.dumps(files).encode())


def parse_tests(data: bytes, browser: bool):
    try:
        root = ElementTree.fromstring(data)
    except ElementTree.ParseError:
        raise ValueError("Incomplete JUnit report") from None
    if root.tag not in ("testsuite", "testsuites"):
        raise ValueError("Expected JUnit")
    counts: Counter[str] = Counter()
    passed = set()
    for case in root.iter("testcase"):
        status = "passed"
        declared = case.get("status", "").strip().lower()
        if (
            case.find("failure") is not None
            or case.find("error") is not None
            or declared in {"error", "failed", "failure"}
        ):
            status = "failed"
        elif case.find("skipped") is not None or declared not in {"", "run", "pass", "passed", "success"}:
            # Unknown and interrupted runner states cannot establish coverage.
            status = "skipped"
        counts[status] += 1
        if status == "passed":
            if browser:
                name = case.attrib["classname"].replace("\\", "/").split("/")[-1]
                passed.add(name.removesuffix(".spec.ts"))
            else:
                name = case.attrib["name"].removeprefix("test_")
                passed.add(name.partition("[")[0])
                passed.add(name)
                if name.startswith("source_readers[."):
                    passed.add(name.partition("-")[0].rstrip("]") + "]")
    for suite in root.iter():
        if (
            suite.tag in ("testsuites", "testsuite")
            and "tests" in suite.attrib
            and int(suite.attrib["tests"]) != sum(1 for _ in suite.iter("testcase"))
        ):
            counts["incomplete"] = 1
    if not counts or any(
        int(s.get(k, 0))
        for s in root.iter()
        if s.tag in {"testsuites", "testsuite"}
        for k in ("errors", "failures", "skipped", "disabled")
    ):
        counts["incomplete"] = 1
    return passed, dict(counts)


def filled(item, *keys):
    return isinstance(item, dict) and all(isinstance(item.get(k), str) and item[k].strip() for k in keys)


def valid_record(key, record):
    if not filled(record, "expected", "observed", "reviewer", "artifact", "fixture", "date"):
        return False
    if record.get("result") != "pass":
        return False
    if key.endswith("-live"):
        if key in {"codex-live", "claude-live"} and record.get("provider") != key.split("-")[0] + "_cli":
            return False
        return (
            record.get("kind") == "live"
            and record.get("simulated") is False
            and filled(record, "provider", "model", "authorization")
            and record["provider"].strip().lower() not in {"stub", "fake", "simulated", "mock", "fixture"}
        )
    if record.get("kind") == "human" and record.get("simulated", False) is not False:
        return False
    if key.endswith("-review") or key == "m4-demo":
        return record.get("kind") == "human"
    return record.get("kind") in {"human", "measured"}


def assess(manifest, docker: bytes, browser: bytes, build: str):
    """A local reviewer attests observations. A digest binds approval to the reviewed packet."""
    problems = [field for field in ("fixture", "environment", "tested_at", "reviewer") if not filled(manifest, field)]
    if manifest.get("candidate") != build:
        problems.append("candidate mismatch")
    if manifest.get("database") != "docker-pgvector":
        problems.append("database rehearsal")
    if manifest.get("browser_provider") != "fake":
        problems.append("browser fixture identity")
    observations = manifest.get("observations", {})
    defects = manifest.get("open_defects")
    blocked = False
    if not isinstance(defects, list):
        problems.append("defect review")
    else:
        for defect in defects:
            if isinstance(defect, dict) and (
                defect.get("category") in CRITICAL or defect.get("severity") == "critical"
            ):
                blocked = True
            problems.append("unresolved defect")
    for record in observations.values():
        if isinstance(record, dict) and record.get("result") == "critical":
            blocked = True
    counts = {}
    sets: list[set[str]] = []
    for name, raw in (("docker", docker), ("browser", browser)):
        if not raw or manifest.get(name + "_sha256") != sha(raw):
            problems.append(name + " evidence missing or changed")
            sets.append(set())
            continue
        passed, stats = parse_tests(raw, name == "browser")
        counts[name] = stats
        sets.append(passed)
        if set(stats) != {"passed"}:
            problems.append(name + " incomplete or failing")
    rows = []
    for key, (label, cases, specs, extra) in ROWS.items():
        checks = [(case, case in sets[0]) for case in cases.split()]
        checks.extend((spec, spec in sets[1]) for spec in specs.split())
        checks.extend((k, valid_record(k, observations.get(k))) for k in extra.split())
        missing = [k for k, ok in checks if not ok]
        rows.append(
            [
                key,
                label,
                len(checks) - len(missing),
                len(checks),
                "pending" if missing else "evidence present",
                ", ".join(missing),
            ]
        )
    evidence_id = sha(json.dumps(manifest, sort_keys=True, ensure_ascii=False).encode())
    pending = any(row[4] == "pending" for row in rows) or problems
    return {
        "summary": {
            "decision": "blocked" if blocked else "pending" if pending else "awaiting explicit review",
            "evidence_id": evidence_id,
            "candidate": build,
        },
        "columns": ["Area", "Obligation", "Present", "Required", "Status", "Missing or unverified"],
        "rows": rows,
        "counts": counts,
        "notes": [
            *problems,
            "Evidence counts are not quality scores. Live observations require independent authorization.",
            "The evaluator cannot publish a release or change a workspace.",
        ],
    }


def packet(folder: Path):
    data = json.loads((folder / "evidence.json").read_text(encoding="utf-8-sig"))

    def read(name):
        path = folder / (name + ".xml")
        return path.read_bytes() if path.is_file() else b""

    result = assess(data, read("docker"), read("browser"), candidate())
    # The decision covers the declared digests. Do not follow paths outside this private packet.
    for key, record in data.get("observations", {}).items():
        if not valid_record(key, record):
            continue
        proof = (folder / record["artifact"]).resolve()
        if not (
            proof.is_relative_to(folder.resolve())
            and proof.is_file()
            and proof.stat().st_size
            and record.get("sha256") == sha(proof.read_bytes())
        ):
            result["notes"].append("Missing or changed supporting evidence")
            if result["summary"]["decision"] != "blocked":
                result["summary"]["decision"] = "pending"
            for row in result["rows"]:
                if key in ROWS[row[0]][3].split():
                    row[2] -= 1
                    row[4] = "pending"
                    row[5] = ", ".join(filter(None, (row[5], key)))
    approval = folder / "decision.json"
    summary = result["summary"]
    if approval.is_file() and summary["decision"] == "awaiting explicit review":
        decision = json.loads(approval.read_text(encoding="utf-8-sig"))
        if (
            filled(decision, "reviewer", "date", "reason")
            and decision.get("evidence_id") == summary["evidence_id"]
            and decision.get("decision") == "approve"
        ):
            summary["decision"] = "approved"
    return result


def run(meter):
    """Default CI run has no private evidence. Missing proofs remain visible."""
    return assess({}, b"", b"", "unbound")
