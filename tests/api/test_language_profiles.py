"""Author-owned fixtures, no real model requests."""

import hashlib
import json
from types import SimpleNamespace

from sqlmodel import Session, select
from test_dispatch_policy import LIMIT, configure
from test_source_isolation import REF, book
from test_universe_membership import OTHER, change
from test_visual_review import BASE, setup

from server import llm
from server.db import engine
from server.models import Connection, Translation
from server.services.localization import writing_guide

PAIR = {"revision": 0, "source": "ja", "target": "en"}
NAMES = [
    {"kind": "name", "original": "佐藤明", "preferred": "Akira Sato", "aliases": ["佐藤", "Sato"], "romanization": "Satō Akira"},
    {"kind": "name", "original": "佐藤玲", "preferred": "Rei Sato", "aliases": ["佐藤", "Satō"]},
    {"kind": "address", "original": "先生", "preferred": "Teacher"},
    {"kind": "address", "original": "先生", "preferred": "Master", "speaker": "Rei", "listener": "Kei"},
]


def test_context_ambiguity_and_scopes(client, project):
    url = book(project) + "/language"
    other = client.post("/api/projects", json={"title": "Other"}).json()
    data = {"revision": 0, "source": "ja", "research": "en", "manuscript": "fr-CA", "terms": NAMES, "prose": True}
    client.put(url, json=data).raise_for_status()
    assert client.put(url, json=data).status_code == 409
    assert client.get(url).json()["profile"]["manuscript"] == "fr-CA"
    for surname in ("Sato", "Satō", "佐藤"):
        hit, = client.post(url + "/lookup", json={"text": surname}).json()
        assert hit["ambiguous"] and len(hit["choices"]) == 2
    full, = client.post(url + "/lookup", json={"text": "Satō Akira"}).json()
    assert not full["ambiguous"] and full["choices"][0]["preferred"] == "Akira Sato"
    for listener, expected in (("Kei", "Master"), ("Other", "Teacher")):
        hit, = client.post(url + "/lookup", json={"text": "先生", "speaker": "rei", "listener": listener}).json()
        assert hit["choices"][0]["preferred"] == expected
    assert not client.post(book(other) + "/language/lookup", json={"text": "佐藤"}).json()
    with Session(engine()) as s:
        assert "Master" in writing_guide(s, project["id"], "先生")
        assert not writing_guide(s, other["id"], "先生")


def test_book_override_does_not_modify_pinned_release(client, project):
    release = client.post("/api/universes", json=OTHER).json()
    change(client, project, release["id"])
    url = book(project) + "/language"
    client.put(url, json={"revision": 0, "terms": [
        {"kind": "invented", "original": "Konoha", "preferred": "Canopy"}]}).raise_for_status()
    match, = client.post(url + "/lookup", json={"text": "Konoha"}).json()
    assert match["choices"][0]["preferred"] == "Canopy"
    assert client.get(url).json()["aliases"] == OTHER["aliases"]


def test_bidirectional_qualifiers(client, project):
    url = book(project) + "/language"
    for src, target, original, alternative in [
        ("ja", "en", "日没後だけ", "At dusk"), ("en", "ja", "Only after dusk", "夕暮れに")
    ]:
        result = client.post(url + "/compare", json=dict(PAIR, source=src, target=target, passage=original,
                                                         alternative=alternative))
        assert result.is_success, result.text
        assert len(result.json()["detail"]["warnings"]) == 2
    assert len(client.get(url + "/history").json()) == 2


def test_chapter_revisions_and_recycle(client, project):
    url = book(project) + "/language"
    chapters = "/api/projects/" + project["id"] + "/chapters"
    chapter = client.post(chapters, json={"text": "雨。"}).json()
    data = dict(PAIR, chapter=chapter["id"], chapter_revision=chapter["revision"], alternative="Rain.")
    client.post(url + "/compare", json=data).raise_for_status()
    client.post(url + "/compare", json=dict(data, alternative="It rains.")).raise_for_status()
    assert client.get(chapters + "/1").json()["text"] == "雨。"
    client.patch(chapters + "/1", json={"text": "雨と風。"}).raise_for_status()
    assert client.post(url + "/compare", json=data).status_code == 409
    assert all(v["stale"] for v in client.get(url + "/history").json())
    client.delete(chapters + "/1").raise_for_status()
    assert not client.get(url + "/history").json()
    item = "/api/recovery/" + client.get("/api/recovery").json()["items"][0]["id"]
    preview = client.get(item).json()
    assert preview["dependencies"]["translations"] == 2
    client.post(item + "/purge", json=preview).raise_for_status()
    with Session(engine()) as s:
        assert not s.exec(select(Translation)).all()


def unit(client, root, text, edition, allow=False):
    blob = text.encode()
    data = dict(REF, destination="candidate" if "/library/" in root else "research", edition=edition, storage="managed", filename="note.txt", digest=hashlib.sha256(blob).hexdigest(),
                rights=["retain", "extract"] + (["translate"] if allow else []))
    token = client.post(root + "/preview", json=data).json()["confirmation"]
    row = client.post(root + "/register", data={"metadata": json.dumps(data), "confirmation": token},
                      files={"file": ("note.txt", blob)}).json()
    client.post(root + "/" + row["id"] + "/extract", json={}).raise_for_status()
    return {"receipt": row["id"], "unit": "1"}


def test_aligned_editions_and_revocation(client, project):
    root = book(project)
    a = unit(client, root, "日没後だけ", "A")
    b = unit(client, root, "At dusk", "B")
    url = root + "/language"
    assert client.get(url + "/units/" + a["receipt"]).json()[0]["text"] == "日没後だけ"
    data = dict(PAIR, origin=a, reference=b)
    client.post(url + "/compare", json=data).raise_for_status()
    entry, = client.get(url + "/history").json()
    assert entry["origin"]["edition"] == "A" and entry["reference"]["edition"] == "B"
    other = book(client.post("/api/projects", json={"title": "Other"}).json())
    assert client.post(other + "/language/compare", json=data).status_code == 404
    assert client.post(url + "/compare", json=dict(PAIR, origin=a, provider="openai", model="x",
                                                   confirmed=True)).status_code == 403
    client.post(root + "/" + b["receipt"] + "/remove").raise_for_status()
    assert not client.get(url + "/history").json()


def test_machine_translation_budget_and_category(client, project, monkeypatch):
    url = book(project) + "/language"
    with Session(engine()) as s:
        s.add(Connection(provider="openai", api_key="fake"))
        s.commit()
    calls = []

    def send(**kw):
        calls.append(kw)
        return "Morning"

    fake = SimpleNamespace(provider_name="openai", model="test", last_usage={}, _complete_once=send)
    monkeypatch.setattr(llm, "client_for", lambda *args: fake)
    grant = {"operation": "translation", "provider": "openai", "model": "test", "manuscript": True, "fixed": 1500000}
    data = dict(PAIR, passage="朝", provider="openai", model="test", confirmed=True)
    assert client.post(url + "/compare", json=data).status_code == 403
    configure(client, project["id"], [grant], [LIMIT])
    assert client.post(url + "/compare", json=dict(data, confirmed=False)).status_code == 422
    client.post(url + "/compare", json=data).raise_for_status()
    assert client.post(url + "/compare", json=data).status_code == 403
    assert len(calls) == 1 and "朝" in calls[0]["user"]


def test_visual_correction_requires_recheck(client, project):
    visual = setup(client, project)
    url = book(project) + "/language"
    client.post(visual, json=dict(BASE, reading={"text": "朝", "confidence": 90})).raise_for_status()
    origin = {"receipt": visual.split("/")[-2], "unit": "reading-1"}
    data = dict(PAIR, origin=origin, alternative="Morning")
    client.post(url + "/compare", json=data).raise_for_status()
    client.post(visual, json=dict(BASE, revision=1, reading={"text": "夜", "confidence": 82})).raise_for_status()
    assert client.get(url + "/history").json()[0]["stale"]
    assert client.post(url + "/compare", json=data).status_code == 409


def test_library_translation_requires_specific_receipt_and_studio_grant(client, monkeypatch):
    release = client.post("/api/universes", json=OTHER).json()
    root = "/api/sources/library/" + release["universe_id"]
    url = root + "/language"
    with Session(engine()) as s:
        s.add(Connection(provider="openai", api_key="fake"))
        s.commit()
    stub = SimpleNamespace(provider_name="openai", model="fixture", last_usage={},
                           _complete_once=lambda **kw: "After sunset")
    monkeypatch.setattr(llm, "client_for", lambda *args: stub)
    grant = {"operation": "translation", "provider": "openai", "model": "fixture", "source": True, "fixed": 1000}
    configure(client, "studio", [grant], [LIMIT])
    origin = unit(client, root, "日没後", "Original", allow=True)
    request = dict(PAIR, origin=origin, provider="openai", model="fixture", confirmed=True)
    response = client.post(url + "/compare", json=request)
    assert response.is_success, response.text
    assert response.json()["detail"]["alternative"] == "After sunset"
    from test_release_policy import FACT
    claims = "/api/universes/" + release["universe_id"] + "/evidence/claims"
    attempted = client.post(claims, json=dict(FACT, **origin, translation=response.json()["id"]))
    assert attempted.status_code == 409 and "manual alternative" in attempted.text, attempted.text
    review_url = url + "/history/" + response.json()["id"] + "/review"
    correction = {"alternative": "After sundown"}
    assert client.post(review_url, json=correction).status_code == 422
    unsafe = {"alternative": "At noon", "confirmed": True}
    blocked = client.post(review_url, json=unsafe)
    assert blocked.status_code == 422 and "qualifier" in blocked.text
    assert client.post(review_url, json={**unsafe, "reason": "  "}).status_code == 422
    assert len(client.get(url + "/history").json()) == 1
    justified = client.post(review_url, json={**unsafe, "alternative": "Once the sun has set",
                                              "reason": "Temporal order expressed by once."})
    assert justified.is_success and "expressed by once" in justified.json()["detail"]["note"]
    correction["confirmed"] = True
    reviewed = client.post(review_url, json=correction)
    assert reviewed.is_success, reviewed.text
    assert not reviewed.json()["detail"]["provider"]
    assert reviewed.json()["detail"]["alternative"] == "After sundown"
    assert reviewed.json()["id"] != response.json()["id"]
    assert client.post(claims, json=dict(FACT, **origin, translation=reviewed.json()["id"])).is_success
    assert client.post(url + "/compare", json=dict(PAIR, passage="朝", alternative="Morning")).status_code == 422
    client.put(url, json={"revision": 0, "research": "de"}).raise_for_status()
    assert client.get(url + "/history").json()[0]["stale"]
    assert client.post(url + "/compare", json=request).status_code == 409
    assert client.post(review_url, json=correction).status_code == 409


def test_translation_quality_hints():
    from server.services.localization import translation_checks as check
    assert not check("seventeen meters", "十七メートル", "en")
    assert not check("１７ kilometers", "17キロメートル", "en")
    assert "numbers" in check("seventeen meters", "七メートル", "en")[0]
    assert "direction" in check("South pier", "北港", "en")[0]
    assert not check("East gate", "東門", "en")
    assert "commentary" in check("東門", "English translation: East gate", "ja")[0]
    assert "units" in check("5 meters", "5マイル", "en")[0]
    assert "pronoun" in check("出た。", "She left.", "ja")[0]
    assert "honorific" in check("凪さん", "Nagi", "ja")[0]
    assert "request" in check("凪", '{"passage":"凪"}', "ja")[0]
    assert "direction" in check("From east to west", "西から東へ", "en")[0]
    assert "paragraphs" in check("朝\n\n昼", "Morning", "ja")[0]
    assert "negation" in check("進む。", "Do not advance.", "ja")[0]
    assert "untranslated" in check("東へ", "東へ", "ja")[0]
    assert "lantern" in check("A lantern fell", "lanternが落ちた", "en")[0]
    assert "negation" in check("They left", "出発しません", "en")[0]
    assert not check("It might rain", "雨が降るかもしれない", "en")
    assert "island" in check("An island", "小さな船", "en")[0]
    assert "map" in check("Two maps", "船", "en")[-1]
    assert not check("A forest and a map", "森と地図", "en")
    assert "walks or runs" in check("彼は走った", "He walked.", "ja")[0]


def test_local_language_constraints_do_not_guess_ambiguous_names():
    from server.services.localization import Profile, local_translation, matches

    profile = Profile(revision=0, terms=NAMES)
    text = "佐藤さんは南へ。"
    hits = matches(profile, [], text, "", "")
    _, prompt = local_translation(text, "ja", "en", "", "", hits, "ja")
    assert "Akira" not in prompt and "Rei" not in prompt
    assert "south" in prompt and "-san" in prompt and text in prompt
    sample = "The west tower might be 23 kilometers away."
    _, prompt = local_translation(sample, "en", "ja", "", "", [], "ja")
    assert "西" in prompt and "かもしれない" in prompt and "キロメートル" in prompt and sample in prompt


def test_revoked_translation_draft_is_discarded(client, project, monkeypatch):
    url = book(project) + "/language"
    with Session(engine()) as s:
        s.add(Connection(provider="openai", api_key="fake"))
        s.commit()
    grant = {"operation": "translation", "provider": "openai", "model": "mock", "manuscript": True, "fixed": 10}
    configure(client, project["id"], [grant], [LIMIT])

    def revoke(*args):
        configure(client, project["id"], [], revision=1)
        return "Do not retain"

    monkeypatch.setattr(llm, "translate", revoke)
    data = dict(PAIR, passage="草", provider="openai", model="mock", confirmed=True)
    result = client.post(url + "/compare", json=data)
    assert result.status_code == 403 and "discarded" in result.text
    assert client.get(url + "/history").json() == []


def test_name_and_direction_adjustments_preserve_raw_response(client, project, monkeypatch):
    url = book(project) + "/language"
    with Session(engine()) as s:
        s.add(Connection(provider="ollama", base_url="http://127.0.0.1:55439"))
        s.commit()
    configure(client, project["id"], [{"operation": "translation", "provider": "ollama",
                                       "model": "mock", "manuscript": True, "billing": "local"}])
    client.put(url, json={"revision": 0, "terms": NAMES}).raise_for_status()

    def translate(route, scope, source, system, prompt):
        assert "Akira Sato" in prompt
        return "Akira Satoは東の橋へ向かった。"

    monkeypatch.setattr(llm, "translate", translate)
    body = {"source": "en", "target": "ja", "revision": 1, "provider": "ollama", "model": "mock",
            "passage": "Akira Sato went to the west bridge.", "confirmed": True}
    result = client.post(url + "/compare", json=body)
    assert result.is_success, result.text
    entry, = client.get(url + "/history").json()
    assert entry["machine_output"] == "Akira Satoは東の橋へ向かった。"
    assert entry["alternative"] == "佐藤明は西の橋へ向かった。"
    assert entry["original"] == body["passage"] and len(entry["adjustments"]) == 2


def test_translation_ambiguity_and_name_boundaries():
    from server.services.localization import Profile, matches, restore_translation

    profile = Profile(revision=0, terms=NAMES)
    hits = matches(profile, [], "佐藤", "", "")
    assert restore_translation("佐藤", "佐藤", hits, "ja", "en", "ja") == ("佐藤", [])
    for text in ("At the north gate or south gate.", "Go north to the bridge.", "South shore"):
        assert restore_translation(text, "東門", [], "en", "ja", "ja") == ("東門", [])
    hits = matches(profile, [], "Akira Sato", "", "")
    assert restore_translation("Akira Sato", "Akira Satomi", hits, "en", "ja", "ja") == ("Akira Satomi", [])
