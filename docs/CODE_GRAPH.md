# Local code graph

Open `graphify-out/graph.html` in your browser to search symbols, inspect neighbors and filter communities. The viewer works offline. See `graphify-out/GRAPH_REPORT.md` for the indexed commit, connected modules and suggested starting points. Graphify switches the HTML to a community overview above 5,000 nodes. The JSON and CLI retain the individual symbols.

## Developer workflow

Run these commands at the repository root. Use a UTF-8 terminal. In Windows PowerShell, set `$env:PYTHONUTF8 = '1'` for the Graphify CLI.

```sh
git rev-parse HEAD
graphify query "dispatch_policy" --budget 600
graphify explain "dispatch_policy.py"
graphify path "jobs.py" "dispatch_policy.py"
```

Use the graph to locate existing implementations and nearby tests. A graph path can traverse an import in reverse, and inferred edges can be wrong. Check source and tests to establish direction and runtime behavior. Review local changes with Git because the graph covers HEAD only.

After each commit the local hook refreshes the graph synchronously. Unchanged files reuse Graphify's AST cache. Each refresh reconstructs the graph from the current source list to drop removed symbols. After changing branches, pulling, or seeing a refresh failure, compare the report revision with HEAD and run the following command if needed.

```sh
python -I -X utf8 scripts/code_graph.py
```

A failed refresh leaves the commit intact. Check the report again before relying on the graph.

## One-time setup for another checkout

Use a dedicated Python environment with Git and `graphifyy==0.7.5`. Keep the environment outside the source tree. Graphify is optional developer tooling. It is independent of the studio runtime.

```sh
python -m pip install graphifyy==0.7.5
python -I -X utf8 scripts/code_graph.py --install
```

Setup downloads the pinned vis-network 9.1.9 browser library from the npm registry and checks its SHA-512 digest. It builds the initial graph and installs a local `.git/hooks/post-commit` using that Python executable. It refuses to overwrite existing hooks or manage custom hook directories. For an existing hook, integrate the manual refresh command yourself. To disable automatic refresh, remove only the hook marked `Novel OS local Graphify refresh` from that checkout.

## Scope and privacy

The helper reads committed regular Python, TypeScript, TSX, JavaScript, MJS and Rust files under the source roots listed in `scripts/code_graph.py`. Its temporary source snapshot is removed after the build. No application startup, database, model, embedding service or remote graph service is needed. Planning, documents, runtime data, uploads, local configuration, untracked files and unrelated directories are outside the allowlist. The helper enforces its own scope. The extra ignore file provides secondary exclusions for Graphify tools.

Keep `graphify-out/` private. Its cache can contain source fragments from older commits. To purge these, remove the local output directory and repeat setup. Do not share generated files or use repository-wide extraction. This developer index has no connection to the story knowledge graph.
