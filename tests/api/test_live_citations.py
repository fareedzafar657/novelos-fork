"""Opt-in live Ollama drill. Only generated library records and synthetic questions."""
import json
import os
import time

import pytest
from sqlmodel import Session
from test_cited_answers import managed
from test_dispatch_policy import configure
from test_finding_scope import ask
from test_release_policy import approve, link, ok, publish, setup, submit
from test_retrieval_accuracy import check_db

from server import llm
from server.db import engine
from server.models import Agent

HOST = "http://127.0.0.1:55439"
MODEL = "qwen2.5:0.5b"
FACTS = [
    ("Topaz Tower", "entry", "open only in winter"),
    ("Blue Comet", "navigator", "Elda"),
    ("Elda", "birthplace", "Tin Cove"),
    ("Tin Cove", "festival", "Star Night"),
    ("春の城", "旗", "紫の雲"),
    ("朝霧", "師", "緑川"),
    ("緑川", "所属", "月組"),
    ("Yarro", "student_of", "Delwin"),
    ("Neris", "student_of", "Yarro"),
    ("Arrow Bridge", "height", "19 metres"),
    ("Gold Academy", "crest", "black oak"),
    ("Lunar School", "crest", "black oak"),
    ("Marble Square", "statue", "a bronze goose"),
    ("Valley Road", "toll", "two stones"),
    ("Valley Road", "toll", "six stones"),
    ("Storm Point", "guardian", "Emil", "fanon"),
    ("Sunny Ruin", "architect", "Toma", "inferred"),
    ("Salt Finch", "captain", "Nola"),
    ("Nola", "birthplace", "Moss Bank"),
    ("Moss Bank", "emblem", "three silver reeds"),
    ("杏村", "村長", "白川"),
    ("白川", "故郷", "夕島"),
    ("Odel", "student_of", "Bran"),
    ("Pella", "student_of", "Odel"),
]
# Hand-labelled terminal answers and ordered source indices, independent of retrieval.
CASES = [
    ("Topaz Tower entry", "open only in winter", [0]),
    ("Who is Blue Comet's navigator?", "Elda", [1]),
    ("What is the birthplace of the navigator of Blue Comet?", "Tin Cove", [1, 2]),
    ("Blue Comet’s navigator’s birthplace’s festival", "Star Night", [1, 2, 3]),
    ("春の城の旗は？", "紫の雲", [4]),
    ("朝霧の師の所属は？", "月組", [5, 6]),
    ("Who studied under a student of Delwin?", "Neris", [7, 8]),
    ("What is Arrow Bridge's height?", "19 metres", [9]),
    ("Gold Academy crest", "black oak", [10]),
    ("Lunar School crest", "black oak", [11]),
    ("Marble Square statue", "a bronze goose", [12]),
    ("What is Tin Cove's festival?", "Star Night", [3]),
    ("Salt Finch's captain's birthplace's emblem", "three silver reeds", [17, 18, 19]),
    ("杏村の村長の故郷は？", "夕島", [20, 21]),
    ("Who studied under a student of Bran?", "Pella", [22, 23]),
]
NEGATIVES = [
    "Valley Road toll", "Storm Point guardian", "Sunny Ruin architect",
    "Who built Arrow Bridge?", "Did Elda attend Star Night?", "春の城の旗の値段は？",
    "Why does Topaz Tower close?", "Is Yarro older than Neris?",
    "Who owns the bronze goose?", "Gold Academy crest before the war",
    "What is the population of the birthplace of the navigator of Blue Comet?",
    "What does the black oak mean?",
    "What is the age of the captain of Salt Finch?", "杏村の村長の年齢は？",
]


@pytest.mark.skipif(os.getenv("NOVEL_OS_LIVE_CITATIONS") != "1", reason="explicit local Docker drill only")
def test_live_citations(client, isolated_database, monkeypatch, record_property):
    check_db(isolated_database)
    url, root = setup(client)
    claims = []
    for i, (name, attribute, value, *basis) in enumerate(FACTS):
        rid = managed(client, root, f"Register {i}", f"p. {51+i}")
        claims.append(submit(client, url, rid, subject=name, attribute=attribute, value=value,
                             basis=basis[0] if basis else "explicit"))
    approve(client, url, *claims)
    path = link(client, "Live drill", publish(client, url))
    pid = path.split("/")[-2]
    with Session(engine()) as s:
        s.add(Agent(project_id=pid, role="researcher", name="Trial", provider="ollama", model=MODEL,
                    temperature=0))
        s.commit()
    configure(client, pid, [{"provider": "ollama", "operation": "text", "model": MODEL,
                             "billing": "local", "source": True, "manuscript": True}])
    monkeypatch.setenv("OLLAMA_HOST", HOST)
    monkeypatch.setenv("OLLAMA_LOCAL_API_KEY", "not-needed")
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    original = llm.request_text
    calls = []
    drafts = []

    def observe(adapter, route, *args, **kwargs):
        assert route.base_url == HOST and adapter.provider_name == "ollama" and adapter.model == MODEL
        start = time.monotonic()
        result = original(adapter, route, *args, **kwargs)
        calls.append(round(time.monotonic() - start, 2))
        drafts.append(result)
        return result

    monkeypatch.setattr(llm, "request_text", observe)
    for question in NEGATIVES:
        pack = ask(client, path, question)
        assert not pack.get("generation") and not pack.get("cited_answer"), question
        assert pack["sufficiency"]["decision"] != "supported", question
    assert not calls
    withheld = []
    citations = 0
    exact_chains = 0
    exact_values = 0
    for index, (question, expected, indices) in enumerate(CASES):
        pack = ask(client, path, question)
        assert pack.get("generation") and pack["cited_answer"]["answer"] == expected, question
        request = {"inquiry": {"query": question}, "confirmation": pack["generation"]["confirmation"]}
        with monkeypatch.context() as local:
            local.setenv("NOVEL_OS_LLM", "ollama")
            response = client.post(path + "/answer", json=request)
        assert len(drafts) == index + 1
        try:
            draft = json.loads(drafts[-1])
        except ValueError:
            draft = None
        if isinstance(draft, dict):
            exact_values += draft.get("answer") == expected
            exact_chains += draft.get("steps") == [
                {"subject": FACTS[i][0], "attribute": FACTS[i][1], "value": FACTS[i][2], "cite": claims[i]["id"]}
                for i in indices
            ]
        if response.status_code == 422:
            assert response.json()["detail"].startswith("Draft withheld")
            withheld.append(index)
            continue
        answer = ok(response)["cited_answer"]
        assert answer["method"] == "model" and answer["answer"] == expected
        for step, i in zip(answer["steps"], indices, strict=True):
            assert (step["subject"], step["attribute"], step["value"]) == FACTS[i][:3]
            assert step["claim"] == claims[i]["id"] and step["fact"] == claims[i]["fact"]
            assert step["receipt"] == claims[i]["receipt"]
            assert step["locator"].startswith(f"Register {i} · First r1 ·")
            assert step["locator"].endswith(f" · p. {51+i}")
            citations += 1
    assert len(calls) == len(CASES)
    metrics = {"model": MODEL, "seconds": calls, "accepted": len(calls) - len(withheld),
                   "exact_values": exact_values, "exact_chains": exact_chains,
                   "withheld_indices": withheld, "verified_citations": citations, "negatives": len(NEGATIVES)}
    record_property("live_citations", json.dumps(metrics))
    print(json.dumps(metrics))
    assert citations, "No usable model answers"
