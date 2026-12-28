# Workspace release evidence

The workspace suite evaluates nine obligations across M1a through M6. A successful test process confirms execution only. The release decision is separate and does not deploy software, authorize a model or migrate a database.

## Collect the packet

Use a fresh local directory outside Git. The examples use the ignored planning/r1 directory. Keep XML, logs, private observations and reviewer decisions local. Record the exact candidate, environment, fixture revisions, execution times and unverified work.

1. Run the PostgreSQL tests on the disposable Docker **test** service described in [DOCKER.md](DOCKER.md). Capture pytest JUnit as docker.xml. Include fresh and upgraded startup, rollback, the provider compatibility matrix and every case named in [ROWS](../scripts/eval/suites/workspace.py). One way to cover all of them from the repository root with the test service already running is the following.

   ~~~python
   import subprocess
   import sys
   from scripts.docker_db import client_env, compose, run

   endpoint = compose("port", "test", "5432", stdout=subprocess.PIPE, text=True)
   if endpoint.stdout.strip() != "127.0.0.1:55434":
       raise SystemExit("Unexpected test endpoint")
   run(sys.executable, "-m", "pytest", "-o", "addopts=", "tests/api", "tests/continuity",
       "--junitxml=planning/r1/docker.xml", env=client_env("test"))
   ~~~

2. From a clean web checkout run Playwright with e2e/playwright.config.ts, the fake provider and a new temporary data directory. Set PLAYWRIGHT_JUNIT_OUTPUT_FILE to the absolute path to browser.xml in the packet and use --reporter=list,junit. Keep the server ports separate from active work. When splitting runs, combine their testsuite elements under one testsuites root and retain originals.
3. Run the offline benchmarks with the stub. Record misses and counts independently from live quality judgments. Review open defects for each enabled path. Partial, skipped and failed runs cannot establish full coverage.
4. Create evidence.json in the packet. This example produces a deliberately incomplete starting point from the two local XML files. Run at the repository root against the exact tested checkout.

~~~python
import json
from pathlib import Path
from scripts.eval.suites.workspace import ROWS, candidate, sha

folder = Path("planning/r1")
evidence = dict(candidate=candidate(), fixture="", environment="", tested_at="", reviewer="",
                database="docker-pgvector", browser_provider="fake", open_defects=None,
                observations={k: {} for *_, keys in ROWS.values() for k in keys.split()})
for key in ("docker", "browser"):
    evidence[key + "_sha256"] = sha((folder / (key + ".xml")).read_bytes())
with (folder / "evidence.json").open("x", encoding="utf8") as out:
    json.dump(evidence, out, indent=2)
~~~

The fingerprint covers tracked runtime and test inputs on disk. Recollect evidence after changes. A reviewer must verify provenance and that the artifacts correspond to that checkout. Digests detect changes but do not authenticate a reviewer.

## Compare a rerun with its baseline

Create a new packet for each candidate. Preserve the old reports and keep diagnostic retries separate. In particular, a pass with slower clicks does not resolve a failure before the page is interactive. Repeat the original keyboard and pointer actions without pacing and record cold startup limits separately. For the backup journey, use a disposable marked destination outside the test data directory, a temporary encryption key and `E2E_WORKSPACE_REHEARSAL=1`.

Run the Docker suite and browser journeys in sequence when they share one PostgreSQL server. Separate schemas isolate records, but a commit in another schema can change the snapshot used for shortlist reuse. Keep concurrent runs as load diagnostics. If a cache check fails, compare the returned passages and coverage separately from whether a cache entry was stored.

Keep development and production browser runs separate. If a development route fails to load a script, retain the failed XML and console log. Run the complete suite on a local production build against a fresh test workspace and record which server served the assets. Use one complete report per environment. A compiled application check cannot certify a standalone deployment.

Before running the suites, record `candidate()` and a digest of the fixture inputs and test selection. Check both again before assembling the manifest. Set `PREVIOUS_PACKET` and `CURRENT_PACKET` to the two local packet directories and run this comparison from the repository root after creating their manifests.

~~~python
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree
import json
import os

from scripts.eval.suites.workspace import candidate, parse_tests, sha

previous = Path(os.environ["PREVIOUS_PACKET"]).resolve()
current = Path(os.environ["CURRENT_PACKET"]).resolve()
if previous == current:
    raise SystemExit("Choose separate packets")

def read_packet(folder):
    return json.loads((folder / "evidence.json").read_text(encoding="utf-8-sig"))

def identities(folder, manifest, suite):
    raw = (folder / (suite + ".xml")).read_bytes()
    if sha(raw) != manifest[suite + "_sha256"]:
        raise SystemExit(f"{folder.name} {suite} digest mismatch")
    _, counts = parse_tests(raw, suite == "browser")
    cases = Counter((c.attrib["classname"], c.attrib["name"])
                    for c in ElementTree.fromstring(raw).iter("testcase"))
    return cases, counts

old, new = read_packet(previous), read_packet(current)
if new["candidate"] != candidate():
    raise SystemExit("Current checkout differs from tested candidate")
if not new["fixture"] or new["fixture"] != old["fixture"]:
    raise SystemExit("Reconcile changed fixtures before comparing results")
for suite in ("docker", "browser"):
    before, prior = identities(previous, old, suite)
    after, latest = identities(current, new, suite)
    print(suite, prior, "->", latest)
    print("Removed", before - after, "Added", after - before)
~~~

Review each removed, renamed, repeated or added case. A matching count alone can hide a missing journey. For each earlier failure, inspect its individual result in the new XML and record the reason for any remaining gap. This comparison checks test identities and report integrity. Run the strict workspace assessment separately and leave prior approvals with their original packets.

## Diagnose browser startup

Run the four affected journeys from a fresh web checkout with the synthetic API
and a new test database. From `web/` use the following for a focused run.

~~~sh
npm run e2e -- 41-usage 45-schema 46-universe-rules director --workers=1 --retries=0
~~~

The Chromium fixture in [startup.ts](../web/e2e/startup.ts) checks for chunk
load errors and React updates before mount, including on reload. An otherwise
passing journey fails on either signal. Inspect the `browser-startup` attachment
alongside the server log and trace. It records elapsed milliseconds from fixture
setup, chunk paths and HTTP or transport results, plus available console call
frames for pre-mount warnings. Keep these artifacts local.

Distinguish a cold route still compiling at navigation timeout from a failed
script request after the document arrived. A cancelled request during navigation
alone does not prove a broken page. Compare a fresh development server with
the packaged standalone server using the static assets and public directory
from the same build. Verify the build-time API destination points at the test
server. Retain both attempts and record the browser, bundler and asset overrides.
Focused diagnostics do not replace the complete release suites.

## Review the evidence

Check the original reports before combining runs. A failure, error, skip or disabled count on either the top-level report or an individual suite makes the run incomplete. A case marked failed, skipped, interrupted or with an unknown status cannot establish coverage. Preserve each failed attempt and document the cause, fix and matching retest. Record each earlier unresolved defect even when a later subset passes.

Use synthetic tests for software behavior. Keep automated observations separate from human judgments. A simulated human review cannot fill a human requirement. Compare fixtures and the current candidate with the frozen inputs before using any prior record. Keep pending packets in the private evidence folder without a decision file.

Fill the metadata. Set open_defects to a list of unresolved issues with severity, category, observed behavior and recovery instructions. Use an empty list only after reviewing them. Categories data-loss, unauthorized-disclosure and destructive-change, severity critical or any observation with result critical block release. Other unresolved issues remain pending.

An observation requires expected, observed, reviewer, date, fixture, result, kind, artifact and sha256. The artifact is a nonempty file inside the packet. Use its relative path and SHA-256 digest. Keep failed attempts and reruns. A passing result uses pass. Use human for reviews and the M4 demo, human or measured for other non-live records. Live rows require kind live, simulated false, provider, model and an authorization reference. Use codex_cli and claude_cli for the priority routes. Only independently authorized real operations qualify. The harness does not initiate them. Inspect the supporting files for simulation, hidden failures and omissions before signing.

~~~sh
python -m scripts.eval --suite workspace --provider stub --workspace-evidence planning/r1 --out planning/r1/report
~~~

The report lists missing checks and observations for every row. If all evidence is present, it waits for explicit review. A reviewer can create decision.json in the same directory with decision set to approve, reviewer, date, reason and the exact evidence_id from the report. The evaluator never creates this file.

Add --require-release to make a missing approval, pending evidence or a blocked candidate exit with code 2. Invalid packets or execution errors exit nonzero. A normal CI smoke run with --suite all requires no private files and confers no approval. Keep the live transition a separate decision.
