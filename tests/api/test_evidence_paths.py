"""Synthetic evidence chains, including actual publication and revocation."""

import pytest
from test_finding_scope import ask
from test_hybrid_search import search
from test_release_policy import apply, approve, link, publish, setup, source, submit

from server.services.sufficiency import Claim, assess


def test_japanese_particle_in_registered_name():
    claims = {"a": Claim("森の町", "町長", (), True, "楓"),
              "b": Claim("楓", "所属", (), True, "西組")}
    assert assess("森の町の町長は？", claims, {"a"})["id"] == "a"
    assert assess("森の町の町長の所属は？", claims, {"a", "b"})["path"] == ["a", "b"]
    assert assess("森の町の町長の所属は？", claims, {"a"})["decision"] == "abstain"
    assert assess("森の町の人口は？", claims, {"a", "b"})["decision"] == "abstain"
    claims["c"] = Claim("森", "町", (), True, "川")
    assert assess("森の町の町長は？", claims, set(claims))["decision"] == "clarify"


def test_chain_requires_every_current_citation_in_this_book(client):
    library, root = setup(client)
    first = submit(client, library, source(client, root, "Register"), subject="Reef", attribute="keeper",
                   value="Vela", aliases=["The Shoal"])
    receipt = source(client, root, "Official annual roster of coastal crews")
    second = submit(client, library, receipt, subject="Vela", attribute="crew", value="Foam")
    approve(client, library, first, second)
    version = publish(client, library)
    path = link(client, "Seafarers", version)
    other = link(client, "Variant", version)
    apply(client, other, "override", fact=first["fact"], value="Kel")
    query = "What is the crew of the keeper of The Shoal?"
    ids = [first["fact"], second["fact"]]

    def decisions(book, **kwargs):
        return [result["sufficiency"] for result in (
            ask(client, book, query, **kwargs), search(client, book.removesuffix("/evidence"), query, **kwargs))]

    for decision in decisions(path):
        assert decision["path"] == ids and decision["answer"] == "Foam"
    for decision in decisions(other) + decisions(path, chapter=2) + decisions(path, branch="other"):
        assert decision["decision"] == "abstain" and "answer" not in decision
    book = path.removesuffix("/evidence")
    hits = search(client, book, query)["hits"]
    cost = sum(len((hit["text"] + hit["locator"]).encode()) for hit in hits if hit["id"] in ids)
    assert search(client, book, query, budget=cost)["sufficiency"]["path"] == ids
    for kwargs in ({"limit": 1}, {"budget": cost - 1}, {"mode": "vector"}, {"kind": "memory"}):
        result = search(client, book, query, **kwargs)
        assert result["sufficiency"]["decision"] == "abstain"
    client.post(root + "/" + receipt + "/remove").raise_for_status()
    for decision in decisions(path):
        assert decision["decision"] == "abstain" and "path" not in decision


def test_reverse_and_ambiguous_paths():
    edges = {"a": Claim("Bay", "student_of", (), True, "Ash"),
             "b": Claim("Lake", "student_of", (), True, "Bay")}
    question = "Who studied under a student of Ash?"
    result = assess(question, edges, set(edges))
    assert result["path"] == ["a", "b"] and result["answer"] == "Lake"
    edges["c"] = Claim("Fox", "student_of", (), True, "Bay")
    assert assess(question, edges, {"a", "b"})["decision"] == "clarify"
    edges["d"] = Claim("Vale", "flag", ("Bay",), True, "red")
    assert assess("Lake's student_of's flag", edges, set(edges))["decision"] == "clarify"


def test_only_cited_aliases_can_connect_the_steps():
    edges = {"a": Claim("Boat", "owner", (), True, "Heron"),
             "b": Claim("Ira", "home", (), True, "South"),
             "c": Claim("Ira", "age", ("Heron",), True, "27")}
    assert assess("Boat's owner's home", edges, set(edges))["decision"] == "abstain"
    assert assess("Boat's owner's age", edges, set(edges))["path"] == ["a", "c"]


def test_reverse_limit_never_returns_a_partial_set():
    edges = {str(i): Claim(str(i), "student_of", (), True, "Ash") for i in range(51)}
    result = assess("Who studied under a student of Ash?", edges, set(edges))
    assert result["decision"] == "abstain" and "limit" in result["reason"]


@pytest.mark.parametrize("unsafe", ["cycle", "missing", "unsupported", "truncated", "unpacked"])
def test_no_partial_answer(unsafe):
    edges = {"a": Claim("舟", "船長", (), True, "雲"),
             "b": Claim("雲", "出身", (), unsafe != "unsupported", "舟" if unsafe == "cycle" else "峰")}
    if unsafe == "missing":
        del edges["a"]
    result = assess("舟の船長の出身" + ("の長の年齢" if unsafe == "truncated" else "は？"),
                    edges, {"b"} if unsafe == "unpacked" else set(edges))
    assert result["decision"] == "abstain"
    assert set(result) == {"decision", "reason"}


def test_explicit_predicates_preserve_roles_and_conditions():
    claims = {"a": Claim("Brass Lark", "pilot", ("Skiff",), True, "Nur"),
              "b": Claim("Nur", "birthplace", (), True, "West Arm")}
    assert assess("Who pilots Skiff?", claims, set(claims))["id"] == "a"
    assert assess("Where was the pilot of Brass Lark born?", claims, set(claims))["answer"] == "West Arm"
    for query in ("Who owns Skiff?", "Who pilots Skiff at night?", "Who never pilots Skiff?",
                  "Where was the owner of Brass Lark born?", "Who pilots Skiff and why?"):
        assert assess(query, claims, set(claims))["decision"] == "abstain"


def test_researcher_questions_in_linked_room(client, project, monkeypatch):
    from test_universe_membership import OTHER, change

    from server.agents import runtime

    change(client, project, client.post("/api/universes", json=OTHER).json()["id"])
    pid = project["id"]
    tid = client.get(f"/api/projects/{pid}/chapters/1/thread").json()["id"]
    url = f"/api/projects/{pid}/threads/{tid}/messages"
    monkeypatch.setattr(runtime, "run_task", lambda *args, **kwargs: pytest.fail("unguarded generation"))
    for question in ("Who owns Skiff?", "舟の持ち主は？", "canon: Skiff owner"):
        response = client.post(url, json={"body": "@Researcher " + question})
        assert response.is_success, response.text
        assert response.json()["runs"] == []
        assert response.json()["evidence_query"] == question.removeprefix("canon: ")
    from types import SimpleNamespace
    monkeypatch.setattr(runtime, "run_task", lambda *args, **kwargs: SimpleNamespace(id="chat"))
    assert client.post(url, json={"body": "@Researcher general: Ice physics?"}).json()["runs"] == ["chat"]
