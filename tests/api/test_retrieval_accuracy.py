"""Opt-in local Docker evaluation. Only the synthetic corpus and queries enter retrieval."""

import json
import os
import time
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from sqlmodel import Session
from test_hybrid_search import (
    Connection,
    approve,
    build,
    change,
    command,
    configure,
    engine,
    publish,
    root,
    setup,
    status,
    submit,
)
from test_release_policy import ok
from test_source_isolation import REF, register

from scripts.eval.fixtures import TEMPORAL_FACTS, TEMPORAL_QUESTIONS
from scripts.eval.retrieval_accuracy import FROZEN, MODELS, MODES, fixture, visible
from scripts.eval.retrieval_metrics import score
from scripts.eval.suites.temporal_memory import _valid_at
from server import jobs
from server.agents import memory
from server.agents.runtime import ensure_cast
from server.models import Memory
from server.services import pg_candidates, retrieval

BASE = "http://127.0.0.1:51435"
REPORT = os.getenv("NOVEL_OS_ACCURACY_REPORT")
drill = pytest.mark.skipif(not REPORT, reason="explicit Docker accuracy drill only")


@drill
def test_frozen_families():
    corpus, questions, key = fixture()
    assert len({q["query"] for q in questions}) == len(key) == len(questions) == 100
    assert {q["id"] for q in questions} == key.keys()
    seen = set()
    for q in questions:
        required = key[q["id"]]
        assert not seen.intersection(required)
        seen.update(required)
        assert all(visible(corpus[k], q) for k in required)
        assert bool(required) == (q["task"] not in ("ambiguous", "insufficient"))
    for task in {q["task"] for q in questions}:
        batch = [q for q in questions if q["task"] == task]
        assert len(batch) == 10 and sum(q["split"] == "holdout" for q in batch) == 4


def check_db(schema):
    db = engine()
    assert (db.url.host, db.url.port, db.url.database) == ("127.0.0.1", 55434, "novel_os_test")
    assert schema.startswith("novelos_test_")
    with Session(db) as s:
        assert pg_candidates.has_native(s)


@drill
def test_temporal_replay(client, project, isolated_database):
    check_db(isolated_database)
    pid = project["id"]
    ids = {}
    with Session(engine()) as s:
        for fact in TEMPORAL_FACTS:
            old = fact.get("retcon_of")
            if old:
                item = memory.supersede(s, pid, ids[old], fact["content"], fact["chapter"])
            else:
                item = memory.remember(s, pid, "fact", fact["content"], chapter=fact["chapter"])
            ids[fact["key"]] = item.id
        assert len(TEMPORAL_QUESTIONS) == 14
        for case in TEMPORAL_QUESTIONS:
            picked = memory.recall(s, pid, case["q"], as_of=case["as_of"], k=5, touch=False)
            assert picked and picked[0].id == ids[case["gold"]]
            assert all(_valid_at(item, case["as_of"]) for item in picked)


def seed(client, project, corpus):
    lib, sources = setup(client)
    items = {}
    locators = {}
    pid = project["id"]
    with Session(engine()) as s:
        agent = ensure_cast(s, pid)[0].id
        for k, doc in corpus.items():
            if "subject" in doc:
                continue
            chapter = doc.get("start", 1)
            s.add(
                Memory(
                    id=k,
                    kind="fact",
                    content=doc["body"],
                    project_id=pid,
                    chapter=chapter,
                    valid_from_chapter=chapter,
                    valid_to_chapter=doc.get("end"),
                    agent_id=agent if doc.get("private") else None,
                )
            )
            locators[k] = f"Chapter {chapter}"
        s.add(Connection(provider="ollama", base_url=BASE))
        s.commit()
    for k, doc in corpus.items():
        if "subject" not in doc:
            continue
        page = "p. " + str(int(k[1:]))
        meta = dict(REF, family="guide", destination="candidate", title="Islands", locator=page)
        receipt = ok(register(client, sources, meta))["id"]
        items[k] = submit(client, lib, receipt, subject=doc["subject"], aliases=[doc["alias"]], value=doc["body"])
        locators[k] = f"Islands / First r1 / {page}"
    approve(client, lib, *items.values())
    change(client, project, publish(client, lib))
    return {item["fact"]: k for k, item in items.items()}, locators


def literal(s, pid, q, trace):
    docs = retrieval.documents(s, pid, q)
    _, ambiguous = retrieval.resolve(s, pid, q, docs)
    fold = retrieval.loc.fold
    term = fold(q.query)
    matches = [] if ambiguous else [d for d in docs if term in fold(d.body) or any(term == fold(a) for a in d.aliases)]
    matches.sort(key=lambda d: d.subject or d.key)
    ordered = [d.key for d in matches]
    trace.update(eligible=[d.key for d in docs], channels=ordered, fused=ordered, reranked=ordered, ambiguity=ambiguous)
    remaining = q.budget
    hits = []
    for d in matches:
        cost = len((d.body + d.locator).encode())
        if cost <= remaining and len(hits) < q.limit:
            hits.append({"id": d.key, "locator": d.locator, "text": d.body})
            remaining -= cost
    return {"hits": hits, "coverage": {}, "fallback": False}


@drill
def test_accuracy(client, project, isolated_database, monkeypatch):
    check_db(isolated_database)
    model = os.environ["NOVEL_OS_ACCURACY_ENCODER"]
    width, digest = MODELS[model]
    with httpx.Client(base_url=BASE, trust_env=False, timeout=60) as h:
        tags = h.get("/api/tags").json()["models"]
        assert any(t["name"] == model and t["digest"] == digest for t in tags)
    corpus, questions, key = fixture()
    ids, locators = seed(client, project, corpus)
    pid, url = project["id"], root(project)
    with Session(engine()) as s:
        facts = retrieval.documents(s, pid, retrieval.Query(query="audit", kind="library"))
        assert len(facts) == len(ids) == 30
        for fact in facts:
            assert fact.locator == locators[ids[fact.key]] and not fact.embed
    grants = [
        {
            "provider": "ollama",
            "operation": "embedding",
            "billing": "local",
            "model": model,
            "background": bg,
            "source": True,
            "manuscript": True,
        }
        for bg in (False, True)
    ]
    configure(client, pid, grants)
    monkeypatch.delenv("NOVEL_OS_NO_EMBED")
    profile = {"model": model, "dimension": width, "version": digest}
    with httpx.Client(base_url=BASE, trust_env=False, timeout=90) as h:
        h.post("/api/embed", json={"model": model, "input": "Calibration", "truncate": False}).raise_for_status()
    build(client, url, **profile)
    for _ in range(900):
        state = status(client, url)[0]
        if state["status"] != "building":
            break
        time.sleep(1)
    assert state["status"] == "active", state

    def run(case, phase, mode):
        q = retrieval.Query(
            query=case["query"],
            mode="lexical" if mode == "exact" else mode,
            kind=case["kind"],
            chapter=case["chapter"],
            budget=420,
            limit=10,
        )
        eligible = {k for k, doc in corpus.items() if visible(doc, case)}
        trace = {}
        start = time.perf_counter()
        with Session(engine()) as s:
            result = literal(s, pid, q, trace) if mode == "exact" else retrieval.search(s, pid, q, trace=trace)
        ms = round(1000 * (time.perf_counter() - start), 2)

        def rename(k):
            return ids.get(k, k)

        for stage in ("eligible", "fused", "reranked", "channels"):
            values = trace.get(stage, [])
            trace[stage] = (
                {rename(k): v for k, v in values.items()} if isinstance(values, dict) else list(map(rename, values))
            )
            assert set(trace[stage]) <= eligible
        assert set(trace["eligible"]) == eligible
        packed = [rename(hit["id"]) for hit in result["hits"]]
        for hit, k in zip(result["hits"], packed, strict=True):
            assert hit["locator"] == locators[k]
            assert corpus[k]["body"] in hit["text"]
        assert sum(len((hit["text"] + hit["locator"]).encode()) for hit in result["hits"]) <= q.budget
        assert len(packed) <= q.limit
        metrics = score([{k: 3} for k in key[case["id"]]], packed, trace, corpus.keys() - eligible)
        assert not metrics["leaks"]
        if case["task"] == "ambiguous":
            assert metrics["ambiguous"] and not packed
        if q.kind == "memory" and mode in ("vector", "hybrid"):
            if phase in ("revoked", "offline"):
                assert result["coverage"]["memory"] == "unavailable"
                assert result["fallback"] if mode == "hybrid" else not packed
            else:
                # The current index omits superseded memories. Earlier chapter
                # cuts still require those facts in the unchanged scoring key.
                expected = "partial" if any("end" in corpus[k] for k in eligible) else "ready"
                assert result["coverage"]["memory"] == expected and not result["fallback"]
        return dict(
            family=case["id"],
            task=case["task"],
            language=case["language"],
            split=case["split"],
            phase=phase,
            mode=mode,
            ms=ms,
            trace=trace,
            packed=packed,
            fallback=result["fallback"],
            coverage=result["coverage"],
            **metrics,
        )

    with Path(REPORT).open("x", encoding="utf8") as stream:

        def evaluate(phase, cases, modes=MODES):
            for case in cases:
                for mode in modes:
                    row = run(case, phase, mode)
                    print(json.dumps(dict(row, frozen=FROZEN, model=model, digest=digest)), file=stream, flush=True)

        for split in ("development", "holdout"):
            cases = [case for case in questions if case["split"] == split]
            evaluate("forward", cases)
            evaluate("reverse", reversed(cases), MODES[::-1])
        sentinels = [case for case in questions if case["id"].endswith("-1")]
        with monkeypatch.context() as mp:
            pending = []
            mp.setattr(jobs, "_index_pool", SimpleNamespace(submit=lambda fn, *args: pending.append((fn, args))))
            build(client, url, **dict(profile, version=digest + "-replacement"))
            replacement = status(client, url)[0]
            assert replacement["status"] == "building"
            evaluate("indexing", sentinels)
            command(client, url, replacement["id"], "cancel")
            fn, args = pending.pop()
            fn(*args)
        configure(client, pid, [], revision=1)
        evaluate("revoked", sentinels)
        configure(client, pid, grants, revision=2)

        def unavailable(*args, **kwargs):
            raise ConnectionError("Synthetic encoder outage")

        monkeypatch.setattr(retrieval, "encode", unavailable)
        evaluate("offline", sentinels)
