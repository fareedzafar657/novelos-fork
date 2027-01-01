"""Voice layers use only approved, book-owned inputs. All model calls are simulated."""

import pytest
from sqlmodel import Session, select
from test_span_origins import classify

from server.db import engine
from server.models import ReadingShelf, SourceReceipt, Suggestion, VoiceLayer
from server.services.profile_versions import guidance

TEXT = "I waited by the old gate. " * 50
SECRET = "violet oars at dawn"


def ok(r):
    assert r.is_success, r.text
    return r.json() if r.content else None


@pytest.fixture
def book(client, project):
    root = "/api/projects/" + project["id"]
    ch = ok(client.post(root + "/chapters", json={"text": TEXT + "\n\n" + SECRET, "pov": "Kai"}))
    return root, root + "/voice/scopes", ch


def save(client, path, **settings):
    cfg = {"name": "Baseline", "scope": "project", "language": "en", **settings}
    return ok(client.post(path, json={"revision": 0, "settings": cfg}))


def passage(ch, **kwargs):
    return {"chapter": ch["id"], "revision": ch["revision"], **kwargs}


def test_reclassification_rebuilds_only_affected_profiles(client, book):
    root, path, ch = book
    manual = save(client, path, examples=[{"passage": passage(ch, unit="paragraph"), "weight": 0.5}])
    second = save(client, path, name="Other", examples=[{"passage": passage(ch, unit="paragraph", index=1)}])
    auto = save(client, path, scope="author", automatic=True)
    assert manual["versions"][0]["weighted"] == 150
    classify(client, root + "/chapters/1", "ai-assisted", "paragraph", 0, 0.5)
    with Session(engine()) as db:
        versions = {row.id: row for row in db.exec(select(VoiceLayer))}
        assert versions[manual["id"]].versions[-1]["weighted"] == 75
        assert versions[second["id"]].revision == 1
        assert versions[auto["id"]].versions[-1]["weighted"] == 4
    assert client.post(path + "/" + manual["id"] + "/reset", json={"revision": 1}).status_code == 409
    classify(client, root + "/chapters/1", "external", "paragraph", 1)
    library = ok(client.post(path + "/sync"))
    assert SECRET not in str(library)
    assert all(row["versions"][-1]["confidence"] != "descriptive" for row in library["profiles"])


def test_languages_projects_samples_reset_and_compare(client, book):
    root, path, _ch = book
    other = ok(client.post("/api/projects", json={"title": "Other"}))["id"]
    elsewhere = "/api/projects/" + other + "/voice/scopes"
    sample = ok(client.post(root + "/voice/samples", json={"text": TEXT, "title": "Original"}))
    examples = [{"sample": sample["id"]}]
    a = save(client, path, examples=examples)
    japanese = ok(
        client.post(
            "/api/projects/" + other + "/voice/samples",
            json={"text": "\u300c\u96ea\u300d\u3002" * 250, "title": "Snow"},
        )
    )
    different = save(client, elsewhere, language="ja", scope="author", examples=[{"sample": japanese["id"]}])
    version = different["versions"][0]
    assert version["weighted"] == 250 and version["unit"] == "characters"
    assert version["metrics"]["diction"] is None and version["metrics"]["dialogue"] == 100
    payload = {"revision": 1, "settings": a["settings"], "id": a["id"]}
    assert client.post(elsewhere, json=payload).status_code == 404
    assert client.post(elsewhere, json={"revision": 0, "settings": a["settings"]}).status_code == 422
    comparison = ok(
        client.post(
            path + "/" + a["id"] + "/compare",
            json={"revision": 1, "project": other, "other": different["id"], "version": 1},
        )
    )
    assert comparison["score"] is None and "languages" in comparison["reason"]
    ok(client.delete(root + "/voice/samples/" + sample["id"]))
    layer = ok(client.post(path + "/sync"))["profiles"][0]
    assert layer["revision"] == 2 and layer["versions"][-1]["weighted"] == 0
    assert layer["versions"][0]["weighted"] == 300
    ok(client.post(path + "/" + a["id"] + "/reset", json={"revision": 2}))
    assert not ok(client.post(path + "/sync"))["profiles"]
    assert len(ok(client.post(elsewhere + "/sync"))["profiles"]) == 1


def test_shared_sample_retirement_across_languages_and_scopes(client, book):
    root, path, _ = book
    samples = {}
    layers = {}
    for language, text in [("en", TEXT), ("ja", "\u96ea\u304c\u964d\u308b\u3002" * 90)]:
        sample = ok(client.post(root + "/voice/samples", json={"text": text, "title": language}))
        samples[language] = sample["id"]
        for scope in ("author", "project", "narrator", "character", "scene"):
            layers[language, scope] = save(client, path, scope=scope, name=scope, language=language,
                                           examples=[{"sample": sample["id"]}])

    for lang, other in [("en", "ja"), ("ja", "en")]:
        for scope in ("author", "project", "narrator", "character", "scene"):
            url = path + "/" + layers[lang, scope]["id"] + "/compare"
            request = {"revision": 1, "project": root.split("/")[-1], "version": 1,
                       "other": layers[other, scope]["id"]}
            comparison = ok(client.post(url, json=request))
            assert comparison["score"] is None and "languages" in comparison["reason"]

    ok(client.delete(root + "/voice/samples/" + samples["en"]))
    current = {row["id"]: row for row in ok(client.post(path + "/sync"))["profiles"]}
    for (language, _scope), layer in layers.items():
        row = current[layer["id"]]
        assert row["versions"][0]["weighted"] > 0
        if language == "en":
            assert row["revision"] == 2 and row["versions"][-1]["confidence"] == "empty"
        else:
            assert row["revision"] == 1 and row["versions"] == layer["versions"]


def test_exceptions_and_scoped_instructions(client, book, project):
    root, path, ch = book
    ok(client.patch(root + "/voice/profile", json={"style_guide": "Global guide"}))
    layer = save(
        client, path, scope="scene", name="Briefing", examples=[{"passage": passage(ch, unit="paragraph")}]
    )
    target = ok(client.post(root + "/chapters", json={"text": '"Go!"\n' * 250}))
    url = path + "/" + layer["id"]
    args = {"passage": passage(target, unit="scene"), "revision": 1}
    report = ok(client.post(url + "/review", json=args))
    assert report["score"] is not None and any(r["advice"] for r in report["rows"])
    changed = ok(client.post(url + "/exception", json={**args, "reason": "Tactical exchange"}))
    assert changed["versions"][0]["exceptions"] == []
    assert changed["versions"][1]["exceptions"][0]["reason"] == "Tactical exchange"
    report = ok(client.post(url + "/review", json={**args, "revision": 2}))
    assert report["score"] is None and report["exception"] == "Tactical exchange"
    assert ok(client.get(root + "/voice/profile"))["style_guide"] == "Global guide"
    save(client, path, scope="narrator", name="Kai", instruction="Past tense", mode="guide")
    save(client, path, scope="character", name="Rin", listener="Nao", instruction="Speak softly", mode="guide")
    save(
        client,
        path,
        scope="character",
        name="Rin",
        listener="Nao",
        language="ja",
        instruction="Other language",
        mode="guide",
    )
    with Session(engine()) as db:
        pid = project["id"]
        assert guidance(db, pid, narrator="Kai") == "Past tense"
        assert guidance(db, pid, speaker="Rin", listener="Nao") == "Speak softly"
        assert not guidance(db, pid, speaker="Rin", listener="Mori")
        assert not guidance(db, pid)


def test_rejected_and_private_data_never_train(client, book, project):
    root, path, _ch = book
    classify(client, root + "/chapters/1", "external", "paragraph", 1)
    layer = save(client, path, automatic=True)
    assert layer["versions"][0]["weighted"] == 300
    pid = project["id"]
    with Session(engine()) as db:
        receipt = SourceReceipt(
            scope="book/" + pid, details={"destination": "reading", "family": "fanfiction"}, fingerprint="secret"
        )
        db.add(receipt)
        db.flush()
        db.add(
            ReadingShelf(
                receipt_id=receipt.id, revision=1, cutoff=1, analysis=True, transfer=True, notes=[{"text": SECRET}]
            )
        )
        db.add(Suggestion(project_id=pid, chapter=1, kind="voice", status="dismissed", replacement=SECRET * 100))
        db.commit()
    data = ok(client.post(path + "/sync"))
    assert data["feedback"] == {"accepted": 0, "dismissed": 1}
    assert SECRET not in str(data)
    assert data["profiles"][0]["versions"] == layer["versions"]
    sparse = ok(client.post(root + "/chapters", json={"text": "Two words."}))
    assert (
        client.post(
            path + "/" + layer["id"] + "/review", json={"revision": 1, "passage": passage(sparse)}
        ).status_code
        == 409
    )
    ok(client.post(path + "/sync"))
    review = ok(
        client.post(path + "/" + layer["id"] + "/review", json={"revision": 2, "passage": passage(sparse)})
    )
    assert review["score"] is None and review["target"]["confidence"] == "sparse"
