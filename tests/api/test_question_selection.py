"""Fresh synthetic questions across evidence cards and bounded search results."""

import pytest
from test_finding_scope import ask
from test_hybrid_search import search
from test_release_policy import approve, link, publish, setup, source, submit

from server.services import retrieval, sufficiency
from server.services.sufficiency import Claim, assess


def test_reserve_direct_and_linked_citations_before_cutoff(client):
    url, root = setup(client)
    receipt = source(client, root, "Harbor rolls")
    facts = [
        ("Clover Pier", "location", "Willow Reef"),
        ("Willow Reef", "province", "Westbank"),
        ("Westbank", "capital", "Quarry"),
        ("Reef Guard", "standard", "silver disk"),
    ]
    # Lexical decoys can occupy every card or hit before the actual fact.
    facts.extend(("Reef Guard", f"banner use {i}", "Reef Guard banner") for i in range(14))
    items = [submit(client, url, receipt, subject=name, attribute=field, value=value)
             for name, field, value in facts]
    approve(client, url, *items)
    path = link(client, "Watch", publish(client, url))
    book = path.removesuffix("/evidence")
    for query, indices in [
        ("Which banner does Reef Guard use?", [3]),
        ("Where is Clover Pier located?", [0]),
        ("Which province contains the site of Clover Pier?", [0, 1]),
        ("What's the capital of the province of the site of Clover Pier?", [0, 1, 2]),
    ]:
        ids = [items[i]["fact"] for i in indices]
        answer = ask(client, path, query)["cited_answer"]
        assert [step["fact"] for step in answer["steps"]] == ids
        assert answer["answer"] == facts[indices[-1]][2]
        hits = search(client, book, query, limit=len(ids), mode="lexical")
        assert [hit["id"] for hit in hits["hits"]] == ids
        assert hits["sufficiency"]["decision"] == "supported"
        if len(ids) > 1:
            short = search(client, book, query, limit=len(ids) - 1)
            assert short["sufficiency"]["decision"] == "abstain"
        assert "cited_answer" not in ask(client, path, query, chapter=1)


def test_spelling_and_contractions_preserve_relationships():
    claims = {"a": Claim("Jet Bell", "pilot", (), True, "Esme"),
              "b": Claim("Esme", "birthplace", (), True, "Salt Rock")}
    assert assess("Which pilot flies Jet Bell?", claims, {"a"})["id"] == "a"
    query = "What’s the home town of the pilot of Jet Bell?"
    assert assess(query, claims, set(claims))["decision"] == "abstain"
    claims["c"] = Claim("Esme", "hometown", (), True, "Onyx")
    assert assess(query, claims, set(claims))["path"] == ["a", "c"]
    assert assess("Who's Jet Bell's pilot?", claims, {"a"})["id"] == "a"
    assert assess("Who flies Jet Bell during storms?", claims, set(claims))["decision"] == "abstain"


@pytest.mark.parametrize("role", ["mentor", "trainer"])
def test_training_is_directional_and_requires_unique_support(role):
    claims = {"a": Claim("Pine School", "leader", (), True, "Orla"),
              "b": Claim("Orla", role, (), True, "Bram")}
    query = "Who trained the leader of Pine School?"
    assert assess(query, claims, set(claims))["answer"] == "Bram"
    assert assess("Who did the leader of Pine School train?", claims, set(claims))["decision"] == "abstain"
    claims["c"] = Claim("Orla", "trainer" if role == "mentor" else "mentor", (), True, "Lili")
    assert assess(query, claims, {"a", "b"})["decision"] == "clarify"


def test_downstream_note_labels_are_available_for_candidate_selection():
    query = "Who trained the leader of Dawn Hall?"
    assert {"mentor", "trainer"} <= retrieval.tokens(sufficiency.search_terms(query))
    notes = [retrieval.Document("a", "memory", "Dawn Hall — leader: Ulric.", "fact", ""),
             retrieval.Document("b", "memory", "Ulric — mentor: Noor.", "fact", "")]
    assert retrieval.memory_path(query, notes) == ("a", "b")


def test_literal_name_inside_a_path_must_not_be_split_into_another_subject():
    claims = {"a": Claim("House of the Tide", "location", (), True, "Eel Bay"),
              "b": Claim("Eel Bay", "province", (), True, "South")}
    assert assess("Where is House of the Tide located?", claims, {"a"})["id"] == "a"
    query = "Which province contains the site of House of the Tide?"
    assert assess(query, claims, set(claims))["path"] == ["a", "b"]
    claims["c"] = Claim("Tide", "house", (), True, "Dormitory")
    assert assess(query, claims, {"a", "b"})["decision"] == "clarify"
