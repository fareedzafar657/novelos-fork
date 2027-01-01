"""Standalone book compatibility at the HTTP boundary, independent of today's exporter."""

import hashlib
import io
import json
import zipfile

import pytest

TEXT = "Mira saw *雪*."
DOC = {
    "type": "doc",
    "content": [{"type": "paragraph", "content": [
        {"type": "text", "text": "Mira saw "},
        {"type": "text", "marks": [{"type": "italic"}], "text": "雪"},
        {"type": "text", "text": "."},
    ]}],
}
SCRIBE = {
    "role": "scribe", "name": "Wren", "brief": "Stay in past tense.",
    "provider": "ollama", "model": "legacy-local", "temperature": 0.35,
    "use_voice_dna": False, "autonomy": "ask", "enabled": True,
}
PNG = bytes.fromhex(
    "89504e470d0a1a0a0000000d4948445200000001000000010804000000b51c0c02"
    "0000000b4944415478da6364f80f00010501012718e3660000000049454e44ae426082"
)


def _legacy_zip():
    # Keep this format-2 input fixed, without ORM defaults or a universe association.
    # A matching change to both sides of a round trip must not hide a broken import.
    book = {
        "format_version": 2,
        "project": {"id": "old", "title": "Winter Post", "author": "A. Bell", "genre": "Literary"},
        "agents": [{"project_id": "old", "id": "writer", **SCRIBE}],
        "chapters": [
            {"project_id": "old", "id": "one", "number": 1, "title": "Arrival", "pov": "Mira",
             "assigned_agent_id": "writer", "status": "drafting", "text": TEXT, "doc": DOC, "word_count": 3},
            {"project_id": "old", "id": "two", "number": 2, "title": "Departure",
             "text": "The ferry left.", "word_count": 3},
        ],
        "versions": [
            {"id": "v1", "chapter_id": "one", "kind": "draft", "text": "Early frost.", "word_count": 2,
             "produced_by": "agent:writer", "created_at": "2025-01-01T10:00:00"},
            {"id": "v2", "chapter_id": "one", "kind": "snapshot", "text": "Late frost.", "word_count": 2,
             "produced_by": "author", "created_at": "2025-01-01T11:00:00"},
        ],
        "codex": [
            {"project_id": "old", "id": "mira", "kind": "character", "name": "Mira",
             "aliases": ["M"], "facts": {"eyes": "grey"}},
            {"project_id": "old", "id": "port", "kind": "location", "name": "Port"},
        ],
        "codex_links": [{"project_id": "old", "id": "link", "source_id": "mira",
                         "target_id": "port", "label": "lives in"}],
        "memories": [{"project_id": "old", "id": "rule", "kind": "decision",
                      "content": "Mira never swims.", "pinned": True}],
        "voice_samples": [{"project_id": "old", "id": "sample", "text": "Snow fell.", "word_count": 2}],
        "voice_profile": [{"project_id": "old", "id": "voice", "style_guide": "Short sentences.",
                           "traits": {"dialogue_ratio": 0.2}, "never": ["suddenly"]}],
        "media": [{"project_id": "old", "id": "art", "filename": "ice.png", "kind": "cover",
                   "content_type": "image/png", "sha256": hashlib.sha256(PNG).hexdigest(), "size": len(PNG)}],
        "covers": [{"project_id": "old", "id": "cover", "front_media_id": "art", "selected": True}],
        "beta_rounds": [{"project_id": "old", "id": "round", "name": "Preview", "chapters": [1]}],
        "beta_readers": [{"round_id": "round", "id": "reader", "name": "Ada", "token": "old-token"}],
    }
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as archive:
        archive.writestr("book.json", json.dumps(book, ensure_ascii=False))
        archive.writestr("media/art.png", PNG)
    return buf.getvalue()


def _restore(client, data):
    response = client.post("/api/projects/restore", files={"file": ("winter.novelos.zip", data)})
    assert response.status_code == 201, response.text
    return f"/api/projects/{response.json()['id']}"


@pytest.fixture
def legacy(client):
    return _restore(client, _legacy_zip())


def _check_manuscript(client, base, text=TEXT, doc=DOC):
    chapter = client.get(f"{base}/chapters/1").json()
    assert (chapter["text"], chapter["doc"], chapter["pov"]) == (text, doc, "Mira")
    agent, = client.get(f"{base}/agents").json()
    assert {key: agent[key] for key in SCRIBE} == SCRIBE
    assert chapter["assigned_agent_id"] == agent["id"]
    assert agent["chapters"] == [1]
    versions = client.get(f"{base}/chapters/1/versions").json()
    assert [(v["kind"], v["text"], v["produced_by"]) for v in versions] == [
        ("snapshot", "Late frost.", "author"),
        ("draft", "Early frost.", f"agent:{agent['id']}"),
    ]
    assert all(v["chapter_id"] == chapter["id"] for v in versions)
    export = client.get(f"{base}/compile?format=md")
    assert export.status_code == 200
    assert export.text.strip() == (
        f"# Winter Post\n\n*A. Bell · Literary*\n\n## Arrival\n\n{text}\n\n## Departure\n\nThe ferry left."
    )


def test_standalone_edit_and_portable_copy(client, legacy):
    _check_manuscript(client, legacy)
    edit = {"text": "Mira waited.", "doc": {"type": "doc", "content": [
        {"type": "paragraph", "content": [{"type": "text", "text": "Mira waited."}]},
    ]}}
    assert client.patch(f"{legacy}/chapters/1", json=edit).status_code == 200
    _check_manuscript(client, legacy, **edit)
    backup = client.get(f"{legacy}/backup")
    assert backup.status_code == 200
    copy = _restore(client, backup.content)
    assert copy != legacy
    _check_manuscript(client, copy, **edit)
    # Historical versions must still work in the copy, without targeting the original.
    versions = client.get(f"{copy}/chapters/1/versions").json()
    draft = next(v for v in versions if v["kind"] == "draft")
    assert client.post(f"{legacy}/versions/{draft['id']}/restore").status_code == 404
    restored = client.post(f"{copy}/versions/{draft['id']}/restore")
    assert restored.status_code == 200
    assert restored.json()["text"] == "Early frost."
    assert restored.json()["doc"] == {}  # rebuild from Markdown, never show the stale edit
    history = client.get(f"{copy}/chapters/1/versions").json()
    assert len(history) == 3
    assert (history[0]["note"], history[0]["text"]) == ("Before restore", edit["text"])
    _check_manuscript(client, legacy, **edit)


def test_standalone_codex_memory_and_voice(client, legacy):
    entries = {e["name"]: e for e in client.get(f"{legacy}/codex").json()}
    assert entries["Mira"]["aliases"] == ["M"]
    assert entries["Mira"]["facts"] == {"eyes": "grey"}
    link, = client.get(f"{legacy}/codex-links").json()
    assert (link["source_id"], link["label"], link["target_id"]) == (
        entries["Mira"]["id"], "lives in", entries["Port"]["id"],
    )
    rule, = client.get(f"{legacy}/memory").json()
    assert (rule["kind"], rule["pinned"], rule["content"]) == ("decision", True, "Mira never swims.")
    profile = client.get(f"{legacy}/voice/profile").json()
    assert profile["style_guide"] == "Short sentences."
    assert profile["traits"] == {"dialogue_ratio": 0.2}
    assert profile["never"] == ["suddenly"]
    sample, = client.get(f"{legacy}/voice/samples").json()
    assert sample["excerpt"] == "Snow fell."


def test_standalone_cover_and_beta_links_survive_copy(client, legacy):
    copy = _restore(client, client.get(f"{legacy}/backup").content)
    tokens = {"old-token"}
    media_ids = set()
    for base in (legacy, copy):
        cover, = client.get(f"{base}/covers").json()
        assert cover["selected"]
        media, = client.get(f"{base}/media").json()
        assert cover["front_media_id"] == media["id"]
        assert media["id"] not in media_ids
        media_ids.add(media["id"])
        assert client.get(f"/api/media/{cover['front_media_id']}").content == PNG
        preview, = client.get(f"{base}/beta/rounds").json()
        reader, = preview["readers"]
        assert reader["token"] not in tokens
        tokens.add(reader["token"])
        view = client.get(f"/api/read/{reader['token']}").json()
        assert view["reader"]["name"] == "Ada"
        assert view["chapters"] == [{"number": 1, "title": "Arrival", "text": TEXT}]
    assert client.get("/api/read/old-token").status_code == 404
