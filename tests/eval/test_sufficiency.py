"""A high-scoring candidate cannot substitute for direct evidence."""

import pytest

from server.services import sufficiency


def test_ambiguity_and_missing_citations_precede_answering():
    left = sufficiency.Claim("North Marsh", "color", ("Marsh",), True)
    right = sufficiency.Claim("South Marsh", "color", ("Marsh",), True)
    claims = {"left": left, "right": right}
    # Even if the budget hides the other candidate, the name is still ambiguous.
    assert sufficiency.assess("Marsh color", claims, {"left"})["decision"] == "clarify"
    assert sufficiency.assess("North Marsh color", claims, {"right"})["decision"] == "abstain"
    assert sufficiency.assess("North Marsh color", claims, {"left"})["id"] == "left"


@pytest.mark.parametrize("change", [
    {"status": "inferred"}, {"conflict": True}, {"override": {"value": "gray"}},
    {"accounts": [{"replaces": "c"}]},
])
def test_unsafe_source_is_never_an_answer(change):
    account = {"id": "c", "aliases": ["Fen"], "direct": True, "position": "p. 7"}
    fact = {"subject": "Marsh", "attribute": "color", "status": "verified", "override": None, "conflict": False, "accounts": []}
    claim = sufficiency.claim({**fact, **change}, account)
    assert sufficiency.assess("Fen color", {"f": claim}, {"f"})["decision"] == "abstain"


def test_citation_and_question_boundaries():
    fact = {"subject": "雪原", "attribute": "標高", "status": "verified", "override": None, "conflict": False, "accounts": []}
    account = {"id": "c", "aliases": [], "direct": True, "position": "p. 4"}
    claim = sufficiency.claim(fact, account)
    assert claim.matches("雪原の標高は？")
    assert not claim.matches("雪原の標高は冬に変わる？")
    for change in ({"position": ""}, {"direct": False}, {"copied_from": "other"}, {"unseen": "original"}):
        assert not sufficiency.claim(fact, {**account, **change}).direct
