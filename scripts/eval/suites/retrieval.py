"""Deterministic bilingual plumbing check. Fixture coordinates are not model scores."""

TEXTS = ("The courier hid the letter under the bell.", "川の東に橋がある。", "Pears grow in the orchard.")
CASES = [("Where did the courier hide the letter?", 0), ("橋はどこ？", 1),
         ("Where is the river crossing?", 1), ("手紙を隠した場所は？", 0)]
MODES = ("lexical", "vector", "hybrid")


def fixture_vector(value: str) -> list[float]:
    words = (("courier", "letter", "手紙"), ("river", "橋", "川"), ("pear", "orchard"))
    return [float(any(w in value.casefold() for w in group)) for group in words]


def run(meter) -> dict:
    from server.services.retrieval import Document, Query, rank

    docs = [Document(str(i), "memory", body, "fact") for i, body in enumerate(TEXTS)]
    rows = []
    for question, target in CASES:
        vector = fixture_vector(question)
        scores = {d.key: sum(x*y for x, y in zip(vector, fixture_vector(d.body), strict=True)) for d in docs}
        result = {"question": question, "expected": TEXTS[target]}
        for mode in MODES:
            hits = rank(docs, Query(query=question, mode=mode), scores)
            result[mode] = int(bool(hits and hits[0]["id"] == str(target)))
        rows.append(result)
    return {"columns": ["question", "expected", *MODES], "rows": rows,
            "summary": {m: sum(row[m] for row in rows) / len(rows) for m in MODES},
            "notes": ["Top-1 hits on synthetic English and Japanese questions using fixed test vectors."]}
