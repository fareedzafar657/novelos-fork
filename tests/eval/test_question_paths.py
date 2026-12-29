"""Closed field questions and bounded story-note chains."""
import pytest

from server.services import retrieval, sufficiency


@pytest.mark.parametrize(("question", "field"), [
    ("Who founded Dawn Reach?", "founder"),
    ("Who built Dawn Reach?", "builder"),
    ("How high is Dawn Reach?", "height"),
    ("What colour is Dawn Reach?", "color"),
    ("Describe the terrain of Dawn Reach.", "terrain"),
    ("How many people live in Dawn Reach?", "population"),
    ("How much does it cost to enter Dawn Reach?", "fee"),
    ("When does Dawn Reach open?", "opening"),
    ("What is Dawn Reach made of?", "material"),
    ("Who is in command of Dawn Reach?", "leader"),
    ("To whom does Dawn Reach belong?", "owner"),
    ("Who steers the Dawn Reach?", "pilot"),
    ("Which town is Dawn Reach a native of?", "birthplace"),
])
def test_phrase_still_requires_a_verified_field_and_a_packed_citation(question, field):
    def decide(direct=True, packed=True):
        claim = sufficiency.Claim("Morning Strand", field, ("Dawn Reach",), direct, "Test value")
        return sufficiency.assess(question, {"a": claim}, {"a"} if packed else set())["decision"]

    assert decide() == "supported"
    assert decide(direct=False) == decide(packed=False) == "abstain"


@pytest.mark.parametrize("question", [
    "Who built Red Pier before the evacuation?", "Who did not build Red Pier?",
    "Who founded Red Pier and when?", "Who owns Red Pier now?",
    "What colour is Red Pier at night?", "How tall was Red Pier?",
    "What is Red Pier made of besides slate?", "How many people live near Red Pier?",
    "Does Red Pier belong to Fir?", "When does Red Pier open on holidays?",
])
def test_qualifiers_are_not_silently_dropped(question):
    claims = {f: sufficiency.Claim("Red Pier", f, (), True, "Example")
              for f in ("builder", "founder", "owner", "color", "height", "material", "population", "opening")}
    assert sufficiency.assess(question, claims, set(claims))["decision"] == "abstain"


def test_definite_article_does_not_resolve_namesakes():
    claims = {s: sufficiency.Claim(s, "pilot", (), True, s) for s in ("Bramble", "The Bramble")}
    assert sufficiency.assess("Who steers the Bramble?", claims, set(claims))["decision"] == "clarify"


def test_order_only_unambiguous_memory_chains():
    def note(key, body, status="fact"):
        return retrieval.Document(key, "memory", body, status)

    q = "What is the crest of the teacher of the keeper of Noon Post?"
    docs = [note("r", "Beacon (also called Noon Post) — keeper: Arel."),
            note("s", "Arel's teacher is Kez."), note("t", "Kez · crest: ibis.")]
    assert retrieval.memory_path(q, docs[::-1]) == ("r", "s", "t")
    assert not retrieval.memory_path(q, docs[:2])
    assert not retrieval.memory_path(q, docs + [note("a", "Arel - teacher: Sol.")])
    assert not retrieval.memory_path(q, docs[:2] + [note("a", "Kez — crest: Beacon.")])
    assert not retrieval.memory_path(q, docs[:2] + [note("a", "Kez — crest: clouds.", "preference")])
    assert not retrieval.memory_path(q, docs[:2] + [note("a", "Kez saw a crest near the ibis.")])
