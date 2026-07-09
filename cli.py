"""GARI CLI — `python cli.py index <repo>` (design Phase 1 deliverable)."""
from __future__ import annotations
import json
import sys
import time
from collections import defaultdict
from pathlib import Path

from engine.walker import walk_repo
from engine.parser import parse_file
from engine.lang_python import parse_python_file, PyResolver, PYTHON_AVAILABLE
from engine.lang_java import parse_java_file, JavaResolver, JAVA_AVAILABLE
from engine.resolver import load_repo_config, Resolver
from engine.graph import build_graph, analyze
from engine.store import Store


def index(repo_path: str, out_dir: str | None = None):
    t0 = time.time()
    root = Path(repo_path).resolve()
    out = Path(out_dir) if out_dir else root
    db_path = out / ".gari.db"
    if db_path.exists():
        db_path.unlink()

    lang_census: dict = {}
    files = walk_repo(root, lang_census=lang_census)
    for avail, ext, name, pkg in ((PYTHON_AVAILABLE, ".py", "Python", "tree-sitter-python"),
                                  (JAVA_AVAILABLE, ".java", "Java", "tree-sitter-java")):
        if not avail:
            skipped = [f for f in files if f.path.endswith(ext)]
            if skipped:
                lang_census[f"{name} (grammar not installed)"] = len(skipped)
                files = [f for f in files if not f.path.endswith(ext)]
                print(f"[warn]    {len(skipped)} {name} files skipped — "
                      f"run: pip install {pkg}")
    print(f"[walk]    {len(files)} source files")
    dominant = max(lang_census.items(), key=lambda x: x[1]) if lang_census else None
    if dominant and dominant[1] > max(10, len(files) * 2):
        print(f"[warn]    this repo is mostly {dominant[0]} ({dominant[1]} files) — "
              f"GARI v1 analyzes TypeScript/JavaScript only")

    cfg = load_repo_config(root)
    known = {f.path for f in files}
    resolver = Resolver(cfg, known)
    py_resolver = PyResolver(root, known)
    java_resolver = JavaResolver()
    store = Store(db_path)

    parse_results = {}
    for f in files:
        if f.path.endswith(".py"):
            pr = parse_python_file(f.path, Path(f.abs_path).read_bytes())
            lang = "python"
        elif f.path.endswith(".java"):
            pr = parse_java_file(f.path, Path(f.abs_path).read_bytes())
            lang = "java"
        else:
            pr = parse_file(f.path, Path(f.abs_path).read_bytes())
            lang = "tsx" if f.path.endswith((".tsx", ".jsx")) else "ts"
        parse_results[f.path] = pr
        fid = store.add_file(f.path, f.sha1, f.mtime, pr.loc, lang, pr.parse_ok)
        store.add_symbols(fid, pr.symbols)
    n_syms = sum(len(p.symbols) for p in parse_results.values())
    print(f"[parse]   {n_syms} symbols extracted")

    for path2, pr2 in parse_results.items():
        if path2.endswith(".java"):
            java_resolver.register(path2, getattr(pr2, "java_package", ""))

    # --- resolve imports, build edge list ---
    edges, externals = [], set()
    total_imports = builtin_count = asset_count = 0
    barrel_files = {p for p, pr in parse_results.items()
                    if Path(p).stem == "index"
                    and pr.imports and all(i.kind == "reexport" for i in pr.imports)}
    import_names_by_target: dict[str, set[str]] = defaultdict(set)

    for path, pr in parse_results.items():
        if path.endswith(".java"):
            for imp in pr.imports:
                total_imports += 1
                for status, target in java_resolver.resolve(path, imp.source):
                    if status == "internal":
                        edges.append({"src": path, "dst": target, "kind": imp.kind,
                                      "via_barrel": False})
                        store.add_edge(path, target, imp.kind, False,
                                       [imp.source.rsplit(".", 1)[-1]])
                        import_names_by_target[target].add(imp.source.rsplit(".", 1)[-1])
                    elif status == "external":
                        externals.add(target)
                        store.add_external(path, target)
                    elif status == "builtin":
                        builtin_count += 1
            continue
        if path.endswith(".py"):
            for imp in pr.imports:
                total_imports += 1
                for status, target in py_resolver.resolve(path, imp.source, imp.names):
                    if status == "internal":
                        edges.append({"src": path, "dst": target, "kind": imp.kind,
                                      "via_barrel": False})
                        store.add_edge(path, target, imp.kind, False, imp.names)
                        import_names_by_target[target].update(imp.names or ["*"])
                    elif status == "external":
                        externals.add(target)
                        store.add_external(path, target)
                    elif status == "builtin":
                        builtin_count += 1
                    else:
                        store.add_unresolved(path, imp.source, "module not found")
            continue
        for imp in pr.imports:
            total_imports += 1
            res = resolver.resolve(path, imp.source)
            if res.status == "internal":
                via_barrel = res.target in barrel_files
                edges.append({"src": path, "dst": res.target, "kind": imp.kind,
                              "via_barrel": via_barrel})
                store.add_edge(path, res.target, imp.kind, via_barrel, imp.names)
                import_names_by_target[res.target].update(imp.names or ["*"])
                # barrel flattening: also credit the true origins
                if via_barrel:
                    bpr = parse_results[res.target]
                    for rexp in bpr.imports:
                        r2 = resolver.resolve(res.target, rexp.source)
                        if r2.status == "internal":
                            edges.append({"src": path, "dst": r2.target,
                                          "kind": "import", "via_barrel": True})
                            import_names_by_target[r2.target].update(imp.names or ["*"])
            elif res.status == "external":
                externals.add(res.target)
                store.add_external(path, res.target)
            elif res.status == "builtin":
                builtin_count += 1
            elif res.status == "asset":
                asset_count += 1
            else:
                store.add_unresolved(path, imp.source, res.reason or "?")
    print(f"[resolve] {len(edges)} internal edges, {len(externals)} external deps, "
          f"{len(resolver.unresolved) + len(py_resolver.unresolved)} unresolved")

    # --- graph + metrics ---
    file_meta = {p: {"loc": pr.loc} for p, pr in parse_results.items()}
    G = build_graph(file_meta, edges)
    symbols_by_file = {p: pr.symbols for p, pr in parse_results.items()}
    all_unresolved = resolver.unresolved + py_resolver.unresolved + java_resolver.unresolved
    m = analyze(G, symbols_by_file, import_names_by_target,
                externals, len(all_unresolved), max(1, total_imports),
                barrel_files=barrel_files)

    report = {
        "repo": str(root),
        "unsupported_languages": dict(sorted(lang_census.items(),
                                             key=lambda x: -x[1])[:5]),
        "indexed_in_seconds": round(time.time() - t0, 2),
        "stats": {"files": m.file_count, "loc": m.total_loc, "symbols": n_syms,
                  "edges": m.edge_count, "external_deps": m.external_dep_count,
                  "builtin_imports": builtin_count, "asset_imports": asset_count,
                  "max_dependency_depth": m.max_dependency_depth},
        "health": m.health,
        "circular_dependencies": m.cycles,
        "high_risk_clusters": m.high_risk_clusters,
        "most_critical_modules": [{"file": f, "in_degree": d} for f, d in m.time_bombs if d > 0],
        "refactor_candidates": [{"file": f, "out_degree": d} for f, d in m.spaghetti if d > 0],
        "architecture_load_bearers": [{"file": f, "betweenness": round(b, 4)}
                                      for f, b in m.bridges if b > 0],
        "dead_exports": m.dead_exports,
        "layer_violations": m.layer_violations,
        "oversized_files": [{"file": f, "loc": l} for f, l in m.oversized_files],
        "unresolved_imports": [{"file": f, "specifier": s, "reason": r}
                               for f, s, r in all_unresolved],
    }
    # --- optional semantic index (FAISS + bge-small) ---
    from engine.embeddings import Embedder
    emb = Embedder(root)
    if Embedder.libs_available():
        sym_chunks = []
        for path2, pr2 in parse_results.items():
            try:
                lines = Path(root / path2).read_text(errors="ignore").splitlines()
            except OSError:
                lines = []
            for sy in pr2.symbols:
                if sy.parent is None:
                    sym_chunks.append({
                        "name": sy.name, "kind": sy.kind, "exported": sy.exported,
                        "file": path2, "line": sy.start_line, "signature": sy.signature,
                        "body": "\n".join(lines[sy.start_line - 1:sy.end_line])})
        n_emb = emb.build(sym_chunks)
        report["stats"]["embedded_symbols"] = n_emb
        print(f"[embed]   {n_emb} symbols -> FAISS semantic index")
    else:
        print("[embed]   skipped (pip install sentence-transformers faiss-cpu to enable)")

    store.set_meta("report", report)
    store.commit()

    report_path = out / "gari-report.json"
    report_path.write_text(json.dumps(report, indent=2))
    print(f"[done]    health {m.health['score']}/100 · report → {report_path} · db → {db_path}")
    return report


if __name__ == "__main__":
    if len(sys.argv) < 3 or sys.argv[1] != "index":
        print("usage: python cli.py index <repo-path> [out-dir]")
        sys.exit(1)
    index(sys.argv[2], sys.argv[3] if len(sys.argv) > 3 else None)
