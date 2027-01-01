"""End-to-end checks with invented places and records."""
import pytest
from sqlmodel import Session
from test_finding_scope import ask
from test_hybrid_search import root, search
from test_release_policy import approve, link, publish, setup, source, submit

from server.db import engine
from server.models import Memory
from server.services import retrieval


def test_explicit_notes_rank_together_without_becoming_canon(client, project):
    pid = project["id"]
    path = root(project)
    with Session(engine()) as session:
        # Cross the threshold for scoped PostgreSQL lexical candidates.
        for i in range(1001):
            session.add(Memory(project_id=pid, content=f"Record {i} — birthplace: West Hall.", kind="fact"))
        for text, start in [("Moth Yacht — pilot: Fennel.", 1), ("Fennel's birthplace is Sun Pond.", 2),
                            ("Sun Pond · province: Lesser Shore.", 3), ("Fennel - birthplace: Classified.", 9)]:
            session.add(Memory(project_id=pid, content=text, kind="fact", chapter=start, valid_from_chapter=start))
        session.commit()

    q = "Where was the pilot of the Moth Yacht born?"
    data = search(client, path, q, mode="lexical", kind="memory", chapter=3, limit=2)
    assert [h["text"] for h in data["hits"]] == ["Moth Yacht — pilot: Fennel.", "Fennel's birthplace is Sun Pond."]
    assert data["sufficiency"]["decision"] == "abstain"
    before = search(client, path, q, mode="lexical", kind="memory", chapter=1)
    assert "Sun Pond" not in str(before) and "Classified" not in str(before)

    question = "What is the province of the birthplace of the pilot of Moth Yacht?"
    pack = ask(client, path + "/evidence", question, chapter=3)
    assert [c["value"] for c in pack["cards"][:3]] == [
        "Moth Yacht — pilot: Fennel.", "Fennel's birthplace is Sun Pond.", "Sun Pond · province: Lesser Shore.",
    ]
    assert all(c["view"] == "Story" for c in pack["cards"])
    assert not pack.get("cited_answer") and "Classified" not in str(pack)
    limited = search(client, path, question, chapter=3, kind="memory", mode="lexical", budget=100)
    assert sum(len((h["text"] + h["locator"]).encode()) for h in limited["hits"]) <= 100
    assert limited["sufficiency"]["decision"] == "abstain"


def test_canon_paraphrase_and_missing_step(client):
    url, library = setup(client)
    guide = source(client, library, "Fictional ship register")
    entry = submit(client, url, guide, subject="Glasswing", aliases=["Night Finch"], attribute="pilot", value="Orsa")
    origin = submit(client, url, guide, subject="Orsa", attribute="birthplace", value="Lark Harbor")
    approve(client, url, entry, origin)
    path = link(client, "Trial notebook", publish(client, url))
    answer = ask(client, path, "Who steers the Night Finch?")["cited_answer"]
    assert answer["answer"] == "Orsa" and answer["steps"][0]["claim"] == entry["id"]
    chain = ask(client, path, "Where was the pilot of the Glasswing born?")["cited_answer"]
    assert [s["claim"] for s in chain["steps"]] == [entry["id"], origin["id"]]
    for q in ("Who steers Night Finch on holidays?", "What is the rank of the pilot of Glasswing?"):
        pack = ask(client, path, q)
        assert pack["sufficiency"]["decision"] == "abstain" and not pack.get("cited_answer")


@pytest.mark.parametrize("question, near, other, support", [
    ("How old is Miren?", "Miren left at dawn.", "Edo is aged twelve.", "Miren is twelve years old."),
    ("What is the fare for Frost Ferry?", "Frost Ferry sails at five.", "Riverboat fare is free.",
     "Frost Ferry charges two coins."),
    ("Who will rescue the Miners?", "The Miners await help.", "Eli will rescue the pilot.",
     "Rin will rescue the Miners."),
    ("銀の池の広さは？", "銀の池には三羽の鳥がいる。", "湖の面積は五平方キロ。", "銀の池は十平方メートル。"),
    ("北杯の得点は？", "北杯は昨日だった。", "南戦は三点。", "北杯は七点。"),
])
@pytest.mark.parametrize("mode", ["lexical", "vector", "hybrid"])
def test_questions_need_both_topic_and_requested_information(mode, question, near, other, support):
    q = retrieval.Query(query=question, kind="memory", mode=mode, limit=1)
    docs = [retrieval.Document(str(i), "memory", text, "fact") for i, text in enumerate((near, other, support))]
    scores = {"0": 0.99, "1": 0.98, "2": 0.82}
    assert not retrieval.rank(docs[:2], q, scores)
    assert [r["text"] for r in retrieval.rank(docs, q, scores)] == [support]


def test_unknown_price_is_browsable_without_becoming_evidence():
    doc = retrieval.Document("id", "memory", "Willow Barge price is unknown.", "fact")
    ask = retrieval.Query(query="What is the Willow Barge price?")
    assert not retrieval.rank([doc], ask, {})
    assert retrieval.rank([doc], ask.model_copy(update={"query": "Willow Barge price"}), {})
