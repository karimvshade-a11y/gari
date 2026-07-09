"""GARI retrieval strategies (design §6) — each returns structured facts
plus a human-readable receipt of exactly what was read and why.

Facts are computed deterministically; the LLM only narrates them.
"""
from __future__ import annotations
import re
import sqlite3
from dataclasses import dataclass, field
from pathlib import Path


def camel_tokens(name: str) -> str:
    """useAuthToken -> 'use auth token useauthtoken' (for FTS matching)."""
    parts = re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z0-9]+", name)
    toks = [p.lower() for p in parts if p]
    joined = name.lower()
    return " ".join(dict.fromkeys(toks + [joined]))


@dataclass
class Retrieved:
    strategy: str
    facts: dict = field(default_factory=dict)
    files_read: list[str] = field(default_factory=list)
    receipt: str = ""
    found: bool = True


class Retriever:
    def __init__(self, conn: sqlite3.Connection, repo_root: str, embedder=None):
        self.conn = conn
        self.root = Path(repo_root)
        self.embedder = embedder

    # ---------- primitives ----------
    def _symbol(self, name: str):
        return self.conn.execute(
            "SELECT s.name, s.kind, f.path, s.start_line, s.end_line, s.signature, s.parent, s.exported "
            "FROM symbols s JOIN files f ON f.id = s.file_id WHERE s.name = ? "
            "ORDER BY s.exported DESC", (name,)).fetchall()

    def _importers_of_file(self, path: str) -> list[tuple[str, str]]:
        return self.conn.execute(
            "SELECT DISTINCT src_file, names_json FROM edges WHERE dst_file = ?",
            (path,)).fetchall()

    def _imports_of_file(self, path: str) -> list[str]:
        return [r[0] for r in self.conn.execute(
            "SELECT DISTINCT dst_file FROM edges WHERE src_file = ?", (path,))]

    def _files_importing_name(self, symbol: str, defining_file: str) -> list[str]:
        out = []
        for src, names_json in self._importers_of_file(defining_file):
            if names_json and (f'"{symbol}"' in names_json or '"*"' in names_json):
                out.append(src)
        return out

    def _grep_calls(self, symbol: str, in_files: list[str]) -> list[dict]:
        """Best-effort call sites: textual `symbol(` scan inside candidate files."""
        pat = re.compile(rf"(?<![\w$]){re.escape(symbol)}\s*\(")
        hits = []
        for rel in in_files:
            p = self.root / rel
            if not p.is_file():
                continue
            for i, line in enumerate(p.read_text(errors="ignore").splitlines(), 1):
                if pat.search(line):
                    hits.append({"file": rel, "line": i, "text": line.strip()[:160]})
        return hits

    def _find_file(self, needle: str) -> str | None:
        row = self.conn.execute(
            "SELECT path FROM files WHERE path = ? OR path LIKE ? ORDER BY LENGTH(path) LIMIT 1",
            (needle, f"%{needle}%")).fetchone()
        return row[0] if row else None

    # ---------- strategies ----------
    def who_calls(self, symbol: str) -> Retrieved:
        defs = self._symbol(symbol)
        if not defs:
            return Retrieved("graph traversal", found=False,
                             receipt=f"Symbol lookup → '{symbol}' not found in the symbol database.")
        home = defs[0][2]
        parent = defs[0][6]
        candidates = self._files_importing_name(symbol, home) + [home]
        if parent:  # method: callers import the class, not the method (Java/Python)
            candidates += self._files_importing_name(parent, home)
        calls = [c for c in self._grep_calls(symbol, sorted(set(candidates)))
                 if not (c["file"] == home and c["line"] == defs[0][3])]
        return Retrieved(
            "graph traversal + call scan",
            facts={"symbol": symbol, "defined_in": home, "defined_at_line": defs[0][3],
                   "kind": defs[0][1], "callers": calls},
            files_read=sorted(set(c["file"] for c in calls) | {home}),
            receipt=f"Symbol lookup → reverse import edges → scanned "
                    f"{len(set(candidates))} file(s) for call sites → {len(calls)} caller(s).")

    def what_imports(self, target: str) -> Retrieved:
        path = self._find_file(target)
        if not path:
            syms = self._symbol(target)
            if syms:
                path = syms[0][2]
        if not path:
            return Retrieved("graph traversal", found=False,
                             receipt=f"No file or symbol matching '{target}'.")
        importers = [{"file": s, "names": n} for s, n in self._importers_of_file(path)]
        return Retrieved("graph traversal",
                         facts={"target": path, "imported_by": importers},
                         files_read=[path],
                         receipt=f"Reverse edges of {path} → {len(importers)} importer(s). No LLM needed.")

    def where_is(self, symbol: str) -> Retrieved:
        defs = self._symbol(symbol)
        if not defs:
            fts = self.conn.execute(
                "SELECT s.name, s.kind, f.path, s.start_line FROM symbols_fts "
                "JOIN symbols s ON s.id=symbols_fts.rowid JOIN files f ON f.id=s.file_id "
                "WHERE symbols_fts MATCH ? LIMIT 10",
                ('"' + camel_tokens(symbol).split()[0] + '"*',)).fetchall()
            if not fts:
                return Retrieved("symbol lookup", found=False,
                                 receipt=f"'{symbol}' not found (exact or fuzzy).")
            return Retrieved("keyword search (FTS5)",
                             facts={"query": symbol,
                                    "matches": [{"name": n, "kind": k, "file": p, "line": l}
                                                for n, k, p, l in fts]},
                             receipt=f"FTS5 fuzzy match → {len(fts)} candidate(s).")
        return Retrieved("symbol lookup",
                         facts={"definitions": [{"name": n, "kind": k, "file": p, "line": sl,
                                                 "signature": sig, "parent": par}
                                                for n, k, p, sl, el, sig, par, ex in defs]},
                         files_read=[defs[0][2]],
                         receipt=f"Exact symbol lookup → {len(defs)} definition(s). No LLM needed.")

    def what_is(self, symbol: str) -> Retrieved:
        defs = self._symbol(symbol)
        if not defs:
            return Retrieved("symbol lookup", found=False, receipt=f"'{symbol}' not found.")
        name, kind, path, sl, el, sig, parent, exported = defs[0]
        body = self._read_span(path, sl, el, max_lines=60)
        neighbors = {"imports": self._imports_of_file(path)[:8],
                     "imported_by": [s for s, _ in self._importers_of_file(path)][:8]}
        return Retrieved("symbol lookup + 1-hop neighborhood",
                         facts={"symbol": name, "kind": kind, "file": path, "line": sl,
                                "signature": sig, "body": body, "neighbors": neighbors},
                         files_read=[path],
                         receipt=f"Symbol lookup → read {name} ({el - sl + 1} lines) + 1-hop imports.")

    def impact(self, target: str) -> Retrieved:
        path = self._find_file(target)
        if not path:
            syms = self._symbol(target)
            if syms:
                path = syms[0][2]
        if not path:
            return Retrieved("impact BFS", found=False, receipt=f"'{target}' not found.")
        # reverse BFS: who transitively depends on this file (depth <= 3)
        seen, frontier, levels = {path}, [path], []
        for depth in range(1, 4):
            nxt = []
            for f in frontier:
                for src, _ in self._importers_of_file(f):
                    if src not in seen:
                        seen.add(src)
                        nxt.append(src)
            if not nxt:
                break
            levels.append({"depth": depth, "files": sorted(nxt)})
            frontier = nxt
        blast = sum(len(l["files"]) for l in levels)
        return Retrieved("reverse dependency BFS (depth 3)",
                         facts={"target": path, "blast_radius": blast, "levels": levels},
                         files_read=[path],
                         receipt=f"Reverse BFS from {path} → {blast} file(s) affected within 3 hops.")

    def flow_entry_points(self, query: str, limit: int = 5) -> Retrieved:
        """FLOW_EXPLAIN: FAISS semantic entry-point search when available,
        camelCase FTS fallback otherwise; then a forward graph walk."""
        if self.embedder is not None:
            hits = self.embedder.search(query, k=limit)
            if hits:
                entries = hits
                chain_files, visited = [], set()
                cur = entries[0]["file"]
                visited.add(cur); chain_files.append(cur)
                for _ in range(5):
                    outs = [f for f in self._imports_of_file(cur) if f not in visited]
                    if not outs:
                        break
                    cur = outs[0]; visited.add(cur); chain_files.append(cur)
                return Retrieved("semantic search (FAISS) + forward graph walk",
                                 facts={"entry_points": entries, "import_chain": chain_files},
                                 files_read=chain_files,
                                 receipt=f"FAISS semantic search ({len(entries)} hits) -> "
                                         f"forward walk through {len(chain_files)} file(s).")
        words = [w for w in re.findall(r"[a-zA-Z]{3,}", query.lower())
                 if w not in ("the", "how", "does", "explain", "flow", "work", "works", "what")]
        seen_syms, entries = set(), []
        for w in words:
            # progressive prefix fallback: 'authentication' should hit 'auth'
            for probe in (w, w[:6], w[:4]):
                if len(probe) < 3:
                    break
                rows = self.conn.execute(
                    "SELECT s.name, s.kind, f.path, s.start_line FROM symbols_fts "
                    "JOIN symbols s ON s.id=symbols_fts.rowid JOIN files f ON f.id=s.file_id "
                    "WHERE symbols_fts MATCH ? LIMIT ?", ('"' + probe + '"*', limit)).fetchall()
                if rows:
                    for n, k, p, l in rows:
                        if n not in seen_syms:
                            seen_syms.add(n)
                            entries.append({"name": n, "kind": k, "file": p, "line": l})
                    break
        chain_files, chain = [], []
        if entries:
            cur = entries[0]["file"]
            visited = {cur}
            chain_files.append(cur)
            for _ in range(5):
                outs = [f for f in self._imports_of_file(cur) if f not in visited]
                if not outs:
                    break
                cur = outs[0]
                visited.add(cur)
                chain_files.append(cur)
            chain = chain_files
        return Retrieved("keyword entry-point + forward graph walk",
                         facts={"entry_points": entries[:limit], "import_chain": chain},
                         files_read=chain_files,
                         receipt=f"FTS entry search ({len(entries)} hits) → forward walk "
                                 f"through {len(chain)} file(s).")

    # ---------- helpers ----------
    def _read_span(self, rel: str, start: int, end: int, max_lines: int = 60) -> str:
        p = self.root / rel
        if not p.is_file():
            return ""
        lines = p.read_text(errors="ignore").splitlines()
        span = lines[start - 1:min(end, start - 1 + max_lines)]
        return "\n".join(span)
