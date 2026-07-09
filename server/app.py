"""GARI Mission Control server — FastAPI, one process with the engine."""
from __future__ import annotations
import json
import sqlite3
import sys
from pathlib import Path

from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

app = FastAPI(title="GARI Mission Control")
STATE: dict = {"repo": None, "db": None}


def db() -> sqlite3.Connection:
    if STATE["db"] is None:
        raise HTTPException(409, "No repository indexed. POST /api/index first.")
    return STATE["db"]


@app.post("/api/index")
def index_repo(path: str = Query(...)):
    from cli import index as run_index
    repo = Path(path).expanduser().resolve()
    if not repo.is_dir():
        raise HTTPException(404, f"Not a directory: {repo}")
    try:
        report = run_index(str(repo))
    except Exception as e:
        import traceback
        traceback.print_exc()
        raise HTTPException(500, f"Indexing failed: {type(e).__name__}: {e}")
    STATE["repo"] = str(repo)
    STATE["db"] = sqlite3.connect(str(repo / ".gari.db"), check_same_thread=False)
    return {"ok": True, "health": report["health"]["score"]}


def _load_existing(repo: str):
    p = Path(repo) / ".gari.db"
    if p.exists():
        STATE["repo"] = repo
        STATE["db"] = sqlite3.connect(str(p), check_same_thread=False)


@app.get("/api/report")
def report():
    row = db().execute("SELECT value FROM meta WHERE key='report'").fetchone()
    if not row:
        raise HTTPException(404, "No report in database")
    return json.loads(row[0])


@app.get("/api/graph")
def graph():
    conn = db()
    files = conn.execute("SELECT path, loc FROM files").fetchall()
    edges = conn.execute(
        "SELECT src_file, dst_file, kind, via_barrel FROM edges").fetchall()
    rep = json.loads(conn.execute(
        "SELECT value FROM meta WHERE key='report'").fetchone()[0])
    cycle_edges = set()
    for cyc in rep.get("circular_dependencies", []):
        for a, b in zip(cyc, cyc[1:]):
            cycle_edges.add((a, b))
    return {
        "nodes": [{"id": p, "loc": loc} for p, loc in files],
        "edges": [{"source": s, "target": t, "kind": k, "viaBarrel": bool(vb),
                   "inCycle": (s, t) in cycle_edges}
                  for s, t, k, vb in edges if s != t],
    }


@app.get("/api/file")
def file_detail(path: str = Query(...)):
    conn = db()
    frow = conn.execute("SELECT id, loc, parsed_ok FROM files WHERE path=?",
                        (path,)).fetchone()
    if not frow:
        raise HTTPException(404, "Unknown file")
    syms = conn.execute(
        "SELECT name, kind, start_line, end_line, exported, signature, parent "
        "FROM symbols WHERE file_id=? ORDER BY start_line", (frow[0],)).fetchall()
    ins = [r[0] for r in conn.execute(
        "SELECT DISTINCT src_file FROM edges WHERE dst_file=?", (path,))]
    outs = [r[0] for r in conn.execute(
        "SELECT DISTINCT dst_file FROM edges WHERE src_file=?", (path,))]
    return {"path": path, "loc": frow[1], "parsedOk": bool(frow[2]),
            "symbols": [{"name": n, "kind": k, "startLine": sl, "endLine": el,
                         "exported": bool(e), "signature": sig, "parent": par}
                        for n, k, sl, el, e, sig, par in syms],
            "importedBy": sorted(ins), "imports": sorted(outs)}


@app.get("/api/search")
def search(q: str = Query(..., min_length=1)):
    safe = '"' + q.replace('"', "") + '"*'
    rows = db().execute(
        "SELECT s.name, s.kind, f.path, s.start_line FROM symbols_fts "
        "JOIN symbols s ON s.id = symbols_fts.rowid "
        "JOIN files f ON f.id = s.file_id "
        "WHERE symbols_fts MATCH ? LIMIT 25", (safe,)).fetchall()
    return [{"name": n, "kind": k, "file": p, "line": l} for n, k, p, l in rows]


# ---------------- Phase 3: ask endpoint ----------------
from engine.router import route
from engine.retrieval import Retriever
from engine.composer import compose, compose_cycle
from engine.llm import LLM
from engine.embeddings import Embedder

_llm = LLM()


def _embedder():
    return Embedder(STATE["repo"]) if STATE.get("repo") else None


def _retrieve(question: str):
    intent = route(question, llm=_llm)
    r = Retriever(db(), STATE["repo"], embedder=_embedder())
    t, tgt = intent.strategy, intent.target
    if t == "WHO_CALLS" and tgt:
        got = r.who_calls(tgt)
    elif t == "WHAT_IMPORTS" and tgt:
        got = r.what_imports(tgt)
    elif t == "WHERE_IS" and tgt:
        got = r.where_is(tgt)
    elif t == "WHAT_IS" and tgt:
        got = r.what_is(tgt)
    elif t == "IMPACT" and tgt:
        got = r.impact(tgt)
    elif t == "ARCH_REVIEW":
        rep = json.loads(db().execute(
            "SELECT value FROM meta WHERE key='report'").fetchone()[0])
        from engine.retrieval import Retrieved
        got = Retrieved("precomputed metrics",
                        facts={"health": rep["health"],
                               "cycles": rep["circular_dependencies"],
                               "hotspots": rep["refactor_candidates"][:5],
                               "critical": rep["most_critical_modules"][:5],
                               "dead_exports": rep["dead_exports"][:15],
                               "layer_violations": rep["layer_violations"]},
                        receipt="Precomputed metrics from index — zero retrieval cost.")
    else:
        got = r.flow_entry_points(question)
        if t == "FREEFORM":
            got.strategy = "hybrid keyword + graph walk"
    return intent, got


@app.get("/api/ask")
def ask(q: str = Query(..., min_length=2), use_llm: bool = Query(True)):
    intent, got = _retrieve(q)
    base = {"intent": intent.strategy, "tier": intent.tier,
            "target": intent.target, "strategy": got.strategy,
            "receipt": got.receipt, "facts": got.facts, "found": got.found,
            "files_read": got.files_read,
            "llm_available": _llm.available()}
    if not use_llm or not _llm.available() or not got.found:
        return base
    system, prompt = compose(intent.strategy, q, got.facts, got.receipt)
    budget = 1000 if intent.strategy in ("ARCH_REVIEW", "FLOW_EXPLAIN") else 700
    base["answer"] = _llm.complete(prompt, system=system, max_tokens=budget)
    return base


@app.get("/api/ask/stream")
def ask_stream(q: str = Query(..., min_length=2)):
    intent, got = _retrieve(q)
    header = json.dumps({"intent": intent.strategy, "tier": intent.tier,
                         "strategy": got.strategy, "receipt": got.receipt,
                         "found": got.found, "facts": got.facts,
                         "llm_available": _llm.available()})

    def gen():
        yield "meta:" + header + "\n"
        if got.found and _llm.available():
            system, prompt = compose(intent.strategy, q, got.facts, got.receipt)
            for chunk in _llm.stream(prompt, system=system):
                yield chunk
    return StreamingResponse(gen(), media_type="text/plain")


@app.get("/api/explain-cycle")
def explain_cycle(i: int = Query(0)):
    rep = json.loads(db().execute(
        "SELECT value FROM meta WHERE key='report'").fetchone()[0])
    cycles = rep.get("circular_dependencies", [])
    if i >= len(cycles):
        raise HTTPException(404, "No such cycle")
    cyc = cycles[i]
    files = list(dict.fromkeys(cyc))
    import_lines = {}
    for f in files:
        p = Path(STATE["repo"]) / f
        if p.is_file():
            import_lines[f] = [l for l in p.read_text(errors="ignore").splitlines()
                               if l.strip().startswith(("import ", "export ")) and " from " in l]
    system, prompt = compose_cycle(cyc, import_lines)
    if not _llm.available():
        return {"cycle": cyc, "import_lines": import_lines,
                "answer": None, "llm_available": False}
    return {"cycle": cyc, "import_lines": import_lines,
            "answer": _llm.complete(prompt, system=system, max_tokens=600),
            "llm_available": True}


UI_DIST = ROOT / "ui" / "dist"
if UI_DIST.is_dir():
    app.mount("/assets", StaticFiles(directory=UI_DIST / "assets"), name="assets")

    @app.get("/")
    def root():
        return FileResponse(UI_DIST / "index.html")


if __name__ == "__main__":
    import uvicorn
    if len(sys.argv) > 1:
        _load_existing(sys.argv[1])
    uvicorn.run(app, host="127.0.0.1", port=8471)
