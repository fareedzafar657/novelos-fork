"""Build a private, commit-specific Graphify index without importing any application code."""

import argparse
import hashlib
import io
import json
import os
import shlex
import subprocess
import sys
import tarfile
from base64 import b64encode
from importlib.metadata import version
from pathlib import Path
from tempfile import TemporaryDirectory
from urllib.request import urlopen

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "graphify-out"
ROOTS = {"core", "desktop", "migrations", "novel_os", "packaging", "scripts", "server", "tests", "web"}
EXTENSIONS = {".py", ".ts", ".tsx", ".js", ".mjs", ".rs"}
EXCLUDED = {"planning", "graphify-out", "node_modules", "data", "projects", "uploads", "media",
            "outputs", "form-studio", "target", "build", "dist", "coverage", "venv", "test-results"}
VIS = "vis-network.min.js"
INTEGRITY = "Ft+hLBVyiLstVYSb69Q1OIQeh3FeUxHJn0WdFcq+BFPqs+Vq1ibMi2sb//cxgq1CP7PH4yOXnHxEH/B2VzpZYA=="
CDN = "https://unpkg.com/vis-network/standalone/umd/" + VIS


def git(*args: str) -> bytes:
    return subprocess.check_output(["git", *args], cwd=ROOT)


def allowed(name: str) -> bool:
    p = Path(name)
    # The media page is UI code. Uploaded media lives outside the source roots.
    excluded = EXCLUDED - {"media"} if name.startswith("web/app/") else EXCLUDED
    return (len(p.parts) > 1 and p.parts[0] in ROOTS and p.suffix in EXTENSIONS
            and not any(part.startswith(".") or part.lower() in excluded for part in p.parts)
            and not name.startswith("scripts/eval/results/"))


def snapshot(commit: str) -> list[Path]:
    """Read regular Git blobs only. Neither uncommitted edits nor local excludes are walked."""
    names = [p for p in git("ls-tree", "-rz", "--name-only", commit).decode().split("\0") if allowed(p)]
    files = []
    # Small literal path batches avoid Windows command limits and globbing Next.js routes.
    for start in range(0, len(names), 80):
        batch = names[start:start + 80]
        data = git("--literal-pathspecs", "archive", "--format=tar", commit, "--", *batch)
        with tarfile.open(fileobj=io.BytesIO(data)) as archive:
            for item in archive:
                if not item.isfile() or item.name not in batch:
                    continue
                path = Path(item.name)
                path.parent.mkdir(parents=True, exist_ok=True)
                blob = archive.extractfile(item)
                if blob is None:
                    raise RuntimeError(f"Missing source blob: {path}")
                path.write_bytes(blob.read())
                files.append(path)
    if not files:
        raise RuntimeError("No supported source files found")
    return files


def viewer() -> None:
    """One-time setup. Never execute package scripts or send repository data."""
    url = "https://registry.npmjs.org/vis-network/-/vis-network-9.1.9.tgz"
    with urlopen(url, timeout=45) as response:  # fixed HTTPS registry and pinned SHA-512
        package = response.read()
    if b64encode(hashlib.sha512(package).digest()).decode() != INTEGRITY:
        raise RuntimeError("Viewer dependency integrity check failed")
    with tarfile.open(fileobj=io.BytesIO(package), mode="r:gz") as archive:
        js = archive.extractfile("package/standalone/umd/" + VIS)
        if js is None:
            raise RuntimeError("Viewer asset missing")
        (OUT / VIS).write_bytes(js.read())


def build(commit: str) -> None:
    # Graphify reads GRAPHIFY_OUT at import time. The AST cache survives snapshot cleanup.
    os.environ["GRAPHIFY_OUT"] = str(OUT)
    from graphify.analyze import god_nodes, suggest_questions, surprising_connections
    from graphify.build import build_from_json
    from graphify.cluster import cluster, score_all
    from graphify.export import to_html, to_json
    from graphify.extract import extract
    from graphify.report import generate

    files = snapshot(commit)
    graph = build_from_json(extract(files, cache_root=Path.cwd(), parallel=False))
    if not graph:
        raise RuntimeError("Empty graph")
    groups = cluster(graph)
    labels = {i: str(graph.nodes[max(nodes, key=lambda n: graph.degree[n])].get("label", i))
              for i, nodes in groups.items()}
    detection = {"files": {"code": list(map(str, files)), "document": [], "paper": [], "image": []},
                 "total_files": len(files), "total_words": sum(len(p.read_bytes().split()) for p in files)}
    report = generate(graph, groups, score_all(graph, groups), labels, god_nodes(graph),
                      surprising_connections(graph, groups), detection, {"input": 0, "output": 0},
                      "Novel OS", suggested_questions=suggest_questions(graph, groups, labels),
                      built_at_commit=commit)
    report = report.replace("graphify update .", "python -I -X utf8 scripts/code_graph.py")
    Path("GRAPH_REPORT.md").write_text(report, encoding="utf-8")
    to_json(graph, groups, "graph.json", built_at_commit=commit)
    result = json.loads(Path("graph.json").read_text(encoding="utf-8"))
    paths = {p.as_posix() for p in files}
    seen = {n["source_file"] for n in result["nodes"] if n.get("source_file")}
    if seen != paths:
        raise RuntimeError(f"Source coverage mismatch: {sorted(paths ^ seen)[:10]}")
    to_html(graph, groups, "graph.html", community_labels=labels, node_limit=5000)
    page = Path("graph.html")
    html = page.read_text(encoding="utf-8").replace(CDN, VIS)
    if 'src="' + VIS + '"' not in html:
        raise RuntimeError("Unexpected Graphify HTML template")
    # Avoid the expensive initial layout pass on thousands of nodes. Quote string IDs
    # inside Graphify 0.7.5 neighbor buttons so clicking one actually navigates.
    html = html.replace("  physics: {", "  layout: { improvedLayout: false, randomSeed: 42 },\n  physics: {")
    html = html.replace("JSON.stringify(nid)", "esc(JSON.stringify(nid))")
    policy = "default-src 'none'; script-src 'self' 'unsafe-inline' file:; style-src 'unsafe-inline'; img-src data:"
    html = html.replace("<head>", f'<head><meta http-equiv="Content-Security-Policy" content="{policy}">')
    page.write_text(html, encoding="utf-8")
    if git("rev-parse", "HEAD").decode().strip() != commit:
        raise RuntimeError("HEAD moved during indexing. Run the refresh again.")
    for output in ("GRAPH_REPORT.md", "graph.html", "graph.json"):
        Path(output).replace(OUT / output)
    print(f"Graphify {commit[:8]}: {len(files)} files, {len(graph)} nodes, {graph.number_of_edges()} edges")


def install_hook() -> None:
    hooks = Path(git("rev-parse", "--git-path", "hooks").decode().strip())
    if hooks != Path(".git/hooks") or (ROOT / hooks).is_symlink():
        raise RuntimeError("Custom hooks directory. Add the refresh command to your own post-commit hook.")
    hook = ROOT / hooks / "post-commit"
    python = shlex.quote(Path(sys.executable).as_posix())
    content = ("#!/bin/sh\n# Novel OS local Graphify refresh\n"
               f'{python} -I -X utf8 scripts/code_graph.py || echo "Graphify refresh failed. Rebuild manually." >&2\n')
    hook.parent.mkdir(parents=True, exist_ok=True)
    if hook.exists() and hook.read_text(encoding="utf-8") != content:
        raise RuntimeError(f"Existing hook left untouched: {hook}")
    hook.write_bytes(content.encode())
    hook.chmod(0o755)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install", action="store_true", help="Download the offline viewer and install a local Git hook")
    args = parser.parse_args()
    if version("graphifyy") != "0.7.5":
        raise RuntimeError("Use an isolated Python environment with graphifyy==0.7.5")
    OUT.mkdir(exist_ok=True)
    if OUT.resolve() != OUT or git("ls-files", "--", "graphify-out"):
        raise RuntimeError("Expected an untracked local graphify-out directory")
    if args.install:
        viewer()
    if not (OUT / VIS).is_file():
        raise RuntimeError("Run with --install once to configure the offline viewer")
    commit = git("rev-parse", "HEAD").decode().strip()
    with TemporaryDirectory(dir=OUT) as work:
        os.chdir(work)
        try:
            build(commit)
        finally:
            os.chdir(ROOT)
    if args.install:
        install_hook()


if __name__ == "__main__":
    main()
