<div align="center">

# GARI

### Graph-Augmented Repository Intelligence

**The first fully offline AI software engineering workspace.**

*Now analyzing TypeScript, JavaScript, Python, and Java.*

*The engine finds the truth. The AI only explains it. Nothing ever leaves your machine.*

`Python` · `Tree-sitter` · `NetworkX` · `SQLite` · `FAISS` · `Qwen 2.5 (local)` · `React`

</div>

![GARI Mission Control analyzing Excalidraw](docs/dashboard.png)

---

## Why GARI exists

Every AI coding tool today follows the same recipe: embed the code, stuff chunks into a big cloud model, hope it doesn't hallucinate. GARI inverts that recipe.

**The LLM is the last step, not the first.** Everything GARI tells you about your codebase — every circular dependency, every coupling hotspot, every dead export, every blast radius — is computed by **deterministic static analysis**: Tree-sitter parses, NetworkX proves, SQLite remembers. A small local model (Qwen 2.5 7B, running on a 16GB laptop with **no GPU**) is used for exactly one thing: translating proven facts into human language. It cannot hallucinate a bug into existence, because it never gets to decide what's true.

```
Source Code → Tree-sitter → Symbol DB (SQLite) + Dependency Graph (NetworkX)
            → Deterministic Metrics (cycles, coupling, dead code, layering)
            → Adaptive Retrieval (graph traversal → symbols → FTS → FAISS)
            → Context Composer (3k-token cap)
            → Qwen 2.5 (local, via Ollama)  ← the LAST step
            → Human explanation, with a receipt
```

## Battle-tested on real code

Numbers from indexing **[Excalidraw](https://github.com/excalidraw/excalidraw)** (the popular open-source whiteboard) on a 16GB CPU-only Windows machine:

| Metric | Result |
|---|---|
| Files / lines indexed | **625 files · 177,859 LOC** |
| Indexing time | **~11 seconds** |
| Import edges resolved | **10,013 — 100% resolution, 0 unresolved** |
| Real circular dependencies found | 9 (incl. the known `firebase ↔ Portal ↔ Collab` loop) |
| Highly-coupled cluster detected | 328 files, flagged safely without stalling |
| Blast radius of `common/src/utils.ts` | **471 files**, computed in milliseconds |

The resolver handles the ugly parts of real JavaScript: tsconfig `paths` aliases with `extends` chains and JSONC, npm/pnpm workspaces, barrel files (flattened, not miscounted), Node builtins (`fs/promises`), asset imports (`.scss`, `.svg`, fonts), package subpath imports (`roughjs/bin/core`), and `.d.ts` declarations. Anything it genuinely can't resolve is **counted and shown** — honesty is a feature, not an apology.

## What you get

**🎛 Mission Control** — open a repo, get an instant architecture report with zero AI: a pre-flight status rail (architecture / coupling / dead code / layering / resolution), a health score with an **itemized, auditable deduction ledger** (no vibes — every point is explained), circular dependency chains, god modules, dead exports, and layer violations.

**🕸 Dependency Graph** — an interactive map of your codebase. Node size = coupling. Red edges = cycles. Click any module to inspect its symbols and connections. Adapts its layout and rendering from 10-file repos to 10,000-edge monorepos.

![625-file dependency graph — cycles glow red at the core](docs/graph.png)

**💬 Ask** — natural-language questions with a two-tier router. Structural questions (*"who calls login()?"*, *"what breaks if I change utils.ts?"*) are answered by **pure graph traversal in milliseconds — no LLM involved**. Fuzzy questions (*"how does undo work?"*) use FAISS semantic search to find entry points, then walk the graph. Every answer carries a **retrieval receipt**: which strategy fired, which files were read.

**🔍 Explain** — one click on any detected cycle and the local model produces a concrete refactoring plan (extract a shared interface, invert the dependency) — grounded in the exact import lines Tree-sitter extracted, forbidden from inventing code that isn't in the facts.

![Local AI explaining a real circular dependency, grounded in facts](docs/explain.png)

**🔌 Fully offline** — after a one-time model download, GARI makes zero network calls. Your code never leaves your machine. Ever. The AI layer is optional: without Ollama, every deterministic feature still works.

## Quick start

```bash
# 1. Engine + app
pip install -r requirements.txt
python shell/main.py            # native window (or: python server/app.py → http://127.0.0.1:8471)

# 2. Optional: AI answers (one-time ~4.7GB download, then offline forever)
#    Install Ollama from https://ollama.com, then:
ollama pull qwen2.5:7b-instruct-q4_K_M

# 3. Optional: semantic search (one-time ~130MB model, then offline forever)
pip install sentence-transformers faiss-cpu
```

Paste any TypeScript, JavaScript, Python, or Java repo path into the app. That's it.

Try the included torture-test fixture: `python cli.py index tests/fixtures/nasty` — a synthetic repo with a circular dependency, tsconfig aliases, barrel files, dead exports, and a layer violation. GARI catches all of them.

## Architecture

```
gari/
  engine/           the product
    walker.py         file discovery (.gitignore-aware)
    parser.py         Tree-sitter (TS/JS): imports, exports, symbols, hooks, components
    lang_python.py    Python plugin: parser + module resolver (~300 lines)
    lang_java.py      Java plugin: parser + FQN-map resolver (~170 lines) —
                      each new language is one file; the engine core never changes
    resolver.py       the hard 40%: aliases, workspaces, barrels, builtins, assets
    graph.py          NetworkX: Tarjan SCCs, centrality, dead code, health scoring
    store.py          SQLite + FTS5 (camelCase-aware symbol search)
    router.py         two-tier intent routing (regex fast-path → 7B classification)
    retrieval.py      graph traversal, impact BFS, symbol lookup, flow walking
    embeddings.py     FAISS + bge-small semantic entry points (optional)
    composer.py       3k-token context gatekeeper, anti-fabrication prompts
    llm.py            Ollama client, single hot model, graceful offline degradation
  server/           FastAPI (one process with the engine)
  ui/               React + Cytoscape.js flight console
  shell/            pywebview desktop window
```

Key engineering decisions, and why:

- **Single hot model.** On CPU, swapping models costs 3–8s. Qwen 7B stays pinned (`keep_alive: -1`) and handles both intent classification (forced single-word output, sub-second) and reasoning.
- **SCC discipline.** `simple_cycles` explodes on dense graphs. GARI runs Tarjan first and never enumerates cycles inside components larger than 20 nodes — it flags them whole as high-risk clusters. This is why a 328-file tangle takes milliseconds instead of hanging.
- **3k-token context cap.** A 7B model with a small, pre-verified context outperforms a big model drowning in raw code. The composer sends graph facts first, signatures second, at most 3 symbol bodies — never whole files.
- **Receipts everywhere.** Trust isn't claimed, it's shown: every answer states its retrieval strategy and the files it read.

## Limitations

Honesty is part of the design, so here's what GARI v1 doesn't do:

- **File-level dependency graph, not symbol-level.** "Who calls X" combines graph traversal with a text scan for call sites — accurate for direct calls, blind to dynamic dispatch and callbacks passed by reference.
- **Dead-export detection is a candidate list, not a verdict.** Symbols consumed via reflection, string-based imports, or as a published library's public API can be flagged incorrectly.
- **Layer detection is convention-based** (`hooks/`, `services/`, `api/`...). Unconventional folder structures get no layering analysis.
- **The local model can still embellish**, despite anti-fabrication prompting — which is exactly why every answer carries a retrieval receipt back to the facts.
- **No runtime analysis.** GARI reads structure, not execution — it won't catch performance bugs or logic errors.

## Roadmap

- **Refactor Simulation** *(v2 flagship)* — a virtual wind tunnel for architecture. Mutate a copy of the dependency graph ("what if I extract this interface / move this module?"), re-run the metrics engine, and preview the result before touching code: *"health 36 → 44, cycles 9 → 6, import-level breakage in 3 test files."* GARI stays read-only by design — it emits a precise refactoring plan; you execute it.
- ~~Language plugins: Python, Java~~ ✅ **both shipped** — Go and C# next
- Architecture timeline: metrics evolution across git history
- One-click packaged installers

## The philosophy

GARI is built on a bet: **better engineering beats bigger models.** A dependency graph doesn't hallucinate. Tarjan's algorithm doesn't need a GPU. And a developer trying to understand 178,000 lines of unfamiliar code doesn't need an oracle — they need a map, a flashlight, and an honest guide.

---

*Built by a developer with a 16GB laptop, no GPU, and a strong opinion about where intelligence belongs.*
