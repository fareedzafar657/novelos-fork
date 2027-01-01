"""Developer tooling scope tests. No Graphify installation or application database required."""

import pytest

from scripts import code_graph


@pytest.mark.parametrize("name", [
    "planning/spec.py", ".env", "web/node_modules/lib/index.ts", "server/data/secret.py",
    "form-studio/index.ts", "web/.next/app.js", "projects/draft.py", "scripts/eval/results/run.py",
    "web/media/upload.ts", "server/private.db", "web/app/p/[id]/planning/test.ts",
])
def test_private_or_generated_inputs_are_excluded(name):
    assert not code_graph.allowed(name)


def test_snapshot_only_reads_approved_committed_code(tmp_path, monkeypatch):
    repo = tmp_path / "repo"
    repo.mkdir()
    monkeypatch.setattr(code_graph, "ROOT", repo)
    code_graph.git("init", "-q")
    names = ["web/app/p/[id]/media/page.tsx", "server/main.py", "desktop/src-tauri/build.rs"]
    for name in [*names, "planning/note.py", "web/.env"]:
        source = repo / name
        source.parent.mkdir(parents=True, exist_ok=True)
        source.write_bytes(b"committed")
    code_graph.git("add", "-f", "--", "web", "server", "desktop", "planning")
    tree = code_graph.git("write-tree").decode().strip()
    (repo / "server/main.py").write_bytes(b"unsaved")
    (repo / "server/untracked.py").write_bytes(b"private")
    monkeypatch.chdir(tmp_path)
    files = code_graph.snapshot(tree)
    assert {p.as_posix() for p in files} == set(names)
    assert all(p.read_bytes() == b"committed" for p in files)


def test_preserve_existing_hooks(tmp_path, monkeypatch):
    monkeypatch.setattr(code_graph, "ROOT", tmp_path)
    monkeypatch.setattr(code_graph, "git", lambda *_: b".git/hooks\n")
    hook = tmp_path / ".git/hooks/post-commit"
    hook.parent.mkdir(parents=True)
    hook.write_bytes(b"existing hook")
    with pytest.raises(RuntimeError, match="Existing hook"):
        code_graph.install_hook()
    assert hook.read_bytes() == b"existing hook"
