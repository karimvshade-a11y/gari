"""GARI graph + metrics — deterministic analysis, zero AI (design §5).

SCC discipline: never enumerate cycles inside SCCs larger than
SCC_ENUM_LIMIT nodes; flag them whole as High-Risk Coupled Clusters.
"""
from __future__ import annotations
from dataclasses import dataclass, field
from itertools import islice

import networkx as nx

SCC_ENUM_LIMIT = 20
CYCLE_CAP = 500
GOD_MODULE_OUT_DEGREE = 20
OVERSIZED_FILE_LOC = 800

# path-convention layer inference (design §5); order = allowed direction (top may import bottom)
LAYER_ORDER = ["pages", "app", "components", "hooks", "state", "services", "api", "models", "utils"]
LAYER_HINTS = {
    "pages": ["pages/"], "app": ["app/"], "components": ["components/"],
    "hooks": ["hooks/"], "state": ["store/", "state/", "stores/"],
    "services": ["services/", "service/"], "api": ["api/", "routes/", "controllers/"],
    "models": ["models/", "db/", "database/", "entities/", "schema/"],
    "utils": ["utils/", "lib/", "helpers/", "common/", "shared/"],
}
# pairs that constitute violations: lower layer importing upper layer
_LAYER_RANK = {l: i for i, l in enumerate(LAYER_ORDER)}
ENTRYPOINT_HINTS = ("main.", "index.", ".config.", ".test.", ".spec.", "__tests__/", "conftest.")
_JS_ONLY_HINTS = ("pages/", "app/")   # Next.js conventions — meaningless for Python
_JS_EXTS = (".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs")


def _is_entrypoint(path: str) -> bool:
    if any(h in path for h in ENTRYPOINT_HINTS):
        return True
    return path.endswith(_JS_EXTS) and any(h in path for h in _JS_ONLY_HINTS)


def build_graph(files: dict[str, dict], edges: list[dict]) -> nx.DiGraph:
    """files: path -> {loc,...}; edges: {src,dst,kind,via_barrel}"""
    G = nx.DiGraph()
    for path, meta in files.items():
        G.add_node(path, type="module", **meta)
    for e in edges:
        if e["dst"] in G and e["src"] in G:
            if G.has_edge(e["src"], e["dst"]):
                G[e["src"]][e["dst"]]["count"] += 1
            else:
                G.add_edge(e["src"], e["dst"], kind=e["kind"],
                           via_barrel=e.get("via_barrel", False), count=1)
    return G


def infer_layer(path: str) -> str | None:
    for layer, hints in LAYER_HINTS.items():
        if any(h in path for h in hints):
            return layer
    return None


@dataclass
class Metrics:
    file_count: int = 0
    total_loc: int = 0
    edge_count: int = 0
    external_dep_count: int = 0
    cycles: list[list[str]] = field(default_factory=list)
    high_risk_clusters: list[list[str]] = field(default_factory=list)
    scc_count: int = 0
    time_bombs: list[tuple[str, int]] = field(default_factory=list)     # in-degree top
    spaghetti: list[tuple[str, int]] = field(default_factory=list)      # out-degree top
    bridges: list[tuple[str, float]] = field(default_factory=list)      # betweenness top
    dead_exports: list[dict] = field(default_factory=list)
    layer_violations: list[dict] = field(default_factory=list)
    oversized_files: list[tuple[str, int]] = field(default_factory=list)
    max_dependency_depth: int = 0
    unresolved_count: int = 0
    unresolved_ratio: float = 0.0
    health: dict = field(default_factory=dict)


def _is_test(path: str) -> bool:
    return (".test." in path or ".spec." in path or "__tests__/" in path
            or "/tests/" in path or path.startswith("tests/")
            or "/test/" in path or path.startswith("test/"))


def analyze(G: nx.DiGraph, symbols_by_file: dict[str, list],
            import_names_by_target: dict[str, set[str]],
            external_deps: set[str], unresolved_count: int,
            total_import_count: int, barrel_files: set[str] | None = None) -> Metrics:
    barrel_files = barrel_files or set()
    m = Metrics()
    m.file_count = G.number_of_nodes()
    m.total_loc = sum(d.get("loc", 0) for _, d in G.nodes(data=True))
    m.edge_count = G.number_of_edges()
    m.external_dep_count = len(external_deps)
    m.unresolved_count = unresolved_count
    m.unresolved_ratio = unresolved_count / max(1, total_import_count)

    # --- cycles via SCC discipline ---
    sccs = [c for c in nx.strongly_connected_components(G) if len(c) > 1]
    m.scc_count = len(sccs)
    for scc in sccs:
        if len(scc) > SCC_ENUM_LIMIT:
            m.high_risk_clusters.append(sorted(scc))
        else:
            sub = G.subgraph(scc)
            for cyc in islice(nx.simple_cycles(sub), CYCLE_CAP - len(m.cycles)):
                m.cycles.append(cyc + [cyc[0]])
            if len(m.cycles) >= CYCLE_CAP:
                break

    # --- coupling (tests and barrels excluded: high fan-in/out is their job) ---
    prod = lambda pairs: [(f, d) for f, d in pairs
                          if not _is_test(f) and f not in barrel_files]
    m.time_bombs = sorted(prod(G.in_degree()), key=lambda x: x[1], reverse=True)[:10]
    m.spaghetti = sorted(prod(G.out_degree()), key=lambda x: x[1], reverse=True)[:10]
    k = min(200, m.file_count) if m.file_count > 2 else None
    try:
        bt = nx.betweenness_centrality(G, k=k, seed=42) if k else {}
    except Exception:
        bt = {}
    m.bridges = sorted(bt.items(), key=lambda x: x[1], reverse=True)[:10]

    # --- dead exports ---
    for path, syms in symbols_by_file.items():
        if _is_entrypoint(path):
            continue
        imported_here = import_names_by_target.get(path, set())
        star = "*" in imported_here
        for s in syms:
            if s.exported and s.parent is None and not star and s.name not in imported_here:
                m.dead_exports.append({"file": path, "name": s.name, "kind": s.kind,
                                       "line": s.start_line})

    # --- layer violations ---
    for u, v in G.edges():
        lu, lv = infer_layer(u), infer_layer(v)
        if lu and lv and _LAYER_RANK[lv] < _LAYER_RANK[lu]:
            m.layer_violations.append({"from": u, "from_layer": lu,
                                       "to": v, "to_layer": lv})

    # --- oversized files ---
    m.oversized_files = [(p, d.get("loc", 0)) for p, d in G.nodes(data=True)
                         if d.get("loc", 0) > OVERSIZED_FILE_LOC]

    # --- max dependency depth (on the acyclic condensation) ---
    C = nx.condensation(G)
    m.max_dependency_depth = nx.dag_longest_path_length(C) if C.number_of_nodes() else 0

    m.health = health_score(m, symbols_by_file)
    return m


def health_score(m: Metrics, symbols_by_file: dict[str, list]) -> dict:
    """Transparent, itemized formula (design §5.1)."""
    total_exports = sum(1 for syms in symbols_by_file.values()
                        for s in syms if s.exported and s.parent is None) or 1
    dead_ratio = len(m.dead_exports) / total_exports
    god_count = sum(1 for _, d in m.spaghetti if d > GOD_MODULE_OUT_DEGREE)
    # tiny repos: 2 stray unresolved imports shouldn't max the penalty
    unresolved_pts = (min(2, m.unresolved_count) if m.unresolved_count <= 3
                      else min(10, round(m.unresolved_ratio * 100)))

    deductions = [
        ("Circular dependency groups", min(30, 6 * (m.scc_count))),
        ("God modules (out-degree > 20)", min(20, 2 * god_count)),
        ("Dead exports", min(15, round(dead_ratio * 100 * 0.5))),
        ("Layer violations", min(15, 3 * len(m.layer_violations))),
        ("Unresolved imports", unresolved_pts),
        ("Oversized files (>800 LOC)", min(10, 2 * len(m.oversized_files))),
    ]
    score = 100 - sum(v for _, v in deductions)
    return {"score": max(0, score),
            "deductions": [{"reason": r, "points": -v} for r, v in deductions if v > 0]}
