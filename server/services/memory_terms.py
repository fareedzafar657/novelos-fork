"""Conservative English paraphrases for short memory queries, after visibility filtering."""

from collections.abc import Set

# Related terms are weak search cues, never canonical aliases or generated facts.
_SUBJECTS = (
    "entrance entryway gateway gate doorway",
    "fort fortress stronghold",
    "ship vessel boat",
    "blade sword",
    "necklace pendant",
    "cloak cape",
    "banner flag",
)
_RELATED = {term: frozenset(group.split()) for group in _SUBJECTS for term in group.split()}

# A descriptive value supports a requested property only alongside a matching subject.
_ATTRIBUTES = {
    "hue color colour": (
        "black white grey gray red blue green yellow purple orange brown pink violet "
        "indigo crimson scarlet amber teal turquoise navy gold silver hazel"
    ),
    "material fabric": "wood wooden iron steel metal bronze brass stone glass leather cotton linen silk wool",
    "shape": "round circular oval square triangular rectangular curved straight",
}
_VALUES = {
    term: frozenset((names + " " + values).split())
    for names, values in _ATTRIBUTES.items()
    for term in names.split()
}
_FILLER = frozenset("a an the is are was were of in on to at for what which its has made from does have".split())


def candidate_terms(query: set[str]) -> set[str]:
    """Every indirect property match contains a subject or a subject alias."""
    if len(query) > 12 or query.isdisjoint(_VALUES):
        return query
    return query.union(*(_RELATED[t] for t in query & _RELATED.keys()))


def related_terms(query: set[str], words: Set[str]) -> set[str]:
    """Return nonliteral query terms supported by a memory, at most once each."""
    if len(query) > 12 or query.isdisjoint(_VALUES):
        return set()
    properties = query & _VALUES.keys()
    subjects = query - properties - _FILLER
    aliases = {t for t in subjects & _RELATED.keys() if t not in words and not _RELATED[t].isdisjoint(words)}
    if not aliases and subjects.isdisjoint(words):
        return set()
    supported = {t for t in properties if not _VALUES[t].isdisjoint(words)}
    if not supported:
        return set()
    return aliases | (supported - words)


# One indirect match is weaker than a literal term, two can outweigh one.
RELATED_WEIGHT = 0.65
