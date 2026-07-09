"""GARI import resolver — the hard 40%.

Resolution order (design §4.3):
  1. relative specifiers            (./x, ../y)
  2. tsconfig baseUrl + paths       (@/*, ~/* , custom, with extends chains)
  3. workspace packages             (package.json workspaces, pnpm-workspace.yaml)
  4. extension + index probing      (.ts .tsx .js .jsx .mjs .cjs, /index.*)
  5. external package               (matches a dependency name)
  6. unresolved                     (counted, surfaced — never silently dropped)
"""
from __future__ import annotations
import json
import re
from dataclasses import dataclass, field
from pathlib import Path, PurePosixPath

PROBE_EXTS = [".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs"]

# Node.js standard library (bare names; subpaths like fs/promises count too)
NODE_BUILTINS = {
    "assert", "async_hooks", "buffer", "child_process", "cluster", "console",
    "constants", "crypto", "dgram", "diagnostics_channel", "dns", "domain",
    "events", "fs", "http", "http2", "https", "inspector", "module", "net",
    "os", "path", "perf_hooks", "process", "punycode", "querystring",
    "readline", "repl", "stream", "string_decoder", "timers", "tls",
    "trace_events", "tty", "url", "util", "v8", "vm", "wasi", "worker_threads",
    "zlib", "test",
}

# imports of non-code assets (bundler-resolved): classified, never "unresolved"
ASSET_EXTS = {".css", ".scss", ".sass", ".less", ".styl", ".svg", ".png",
              ".jpg", ".jpeg", ".gif", ".webp", ".ico", ".woff", ".woff2",
              ".ttf", ".otf", ".eot", ".mp3", ".mp4", ".wav", ".webm",
              ".json", ".yaml", ".yml", ".md", ".txt", ".wasm", ".glsl"}


@dataclass
class Resolution:
    status: str                # 'internal' | 'external' | 'unresolved'
    target: str | None = None  # repo-relative path for internal, package name for external
    reason: str | None = None  # why unresolved


@dataclass
class RepoConfig:
    root: Path
    aliases: list[tuple[str, list[str]]] = field(default_factory=list)  # (pattern, targets)
    base_url: Path | None = None
    workspace_pkgs: dict[str, str] = field(default_factory=dict)        # name -> rel dir
    dependencies: set[str] = field(default_factory=set)


def _read_json_loose(p: Path) -> dict:
    """tsconfig files allow comments and trailing commas; strip them."""
    try:
        text = p.read_text(errors="ignore")
        text = re.sub(r"//[^\n]*", "", text)
        text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
        text = re.sub(r",\s*([}\]])", r"\1", text)
        return json.loads(text)
    except Exception:
        return {}


def _load_tsconfig_chain(cfg_path: Path, seen: set[Path] | None = None) -> dict:
    """Merge compilerOptions through the `extends` chain (child wins)."""
    seen = seen or set()
    if cfg_path in seen or not cfg_path.is_file():
        return {}
    seen.add(cfg_path)
    data = _read_json_loose(cfg_path)
    merged: dict = {}
    ext = data.get("extends")
    if isinstance(ext, str) and ext.startswith("."):   # local extends only (npm-package extends skipped offline)
        parent = cfg_path.parent / ext
        if parent.suffix != ".json":
            parent = parent.with_suffix(".json")
        merged = _load_tsconfig_chain(parent, seen)
    parent_opts = merged.get("compilerOptions", {})
    child_opts = data.get("compilerOptions", {}) or {}
    out_opts = {**parent_opts, **child_opts}
    if "paths" in parent_opts and "paths" in child_opts:
        out_opts["paths"] = {**parent_opts["paths"], **child_opts["paths"]}
    return {"compilerOptions": out_opts, "_dir": str(cfg_path.parent)}


def load_repo_config(root: str | Path) -> RepoConfig:
    root = Path(root).resolve()
    cfg = RepoConfig(root=root)

    # --- tsconfig / jsconfig (root-level; nested ones merged with root precedence to nearest) ---
    for name in ("tsconfig.json", "jsconfig.json"):
        p = root / name
        if p.is_file():
            merged = _load_tsconfig_chain(p)
            opts = merged.get("compilerOptions", {})
            base = opts.get("baseUrl")
            if base:
                cfg.base_url = (root / base).resolve()
            for pattern, targets in (opts.get("paths") or {}).items():
                if isinstance(targets, list):
                    cfg.aliases.append((pattern, targets))
            break
    # sort aliases: longest prefix first
    cfg.aliases.sort(key=lambda a: len(a[0]), reverse=True)

    # --- dependencies: merge every package.json in the repo (monorepo reality) ---
    for pj in root.rglob("package.json"):
        if "node_modules" in pj.parts:
            continue
        pdata = _read_json_loose(pj)
        for dep_key in ("dependencies", "devDependencies", "peerDependencies"):
            cfg.dependencies.update((pdata.get(dep_key) or {}).keys())

    # --- workspaces ---
    pkg = _read_json_loose(root / "package.json")
    for dep_key in ("dependencies", "devDependencies", "peerDependencies"):
        cfg.dependencies.update((pkg.get(dep_key) or {}).keys())
    ws_globs: list[str] = []
    ws = pkg.get("workspaces")
    if isinstance(ws, list):
        ws_globs = ws
    elif isinstance(ws, dict):
        ws_globs = ws.get("packages", [])
    pnpm = root / "pnpm-workspace.yaml"
    if pnpm.is_file():
        for line in pnpm.read_text(errors="ignore").splitlines():
            m = re.match(r"\s*-\s*['\"]?([^'\"#]+)", line)
            if m:
                ws_globs.append(m.group(1).strip())
    for g in ws_globs:
        for pdir in root.glob(g):
            pj = pdir / "package.json"
            if pj.is_file():
                pdata = _read_json_loose(pj)
                name = pdata.get("name")
                if name:
                    entry = pdata.get("main") or pdata.get("module") or "index.ts"
                    cfg.workspace_pkgs[name] = str((pdir / entry).resolve())
                    cfg.dependencies.update((pdata.get("dependencies") or {}).keys())
    return cfg


class Resolver:
    def __init__(self, config: RepoConfig, known_files: set[str]):
        self.cfg = config
        self.known = known_files          # repo-relative posix paths
        self.unresolved: list[tuple[str, str, str]] = []  # (from_file, specifier, reason)

    # -- helpers ---------------------------------------------------------
    def _rel(self, abs_path: Path) -> str | None:
        try:
            rel = abs_path.resolve().relative_to(self.cfg.root).as_posix()
        except ValueError:
            return None
        return rel if rel in self.known else None

    def _probe(self, base: Path) -> str | None:
        """Try exact, extensions, and index files."""
        cand = self._rel(base)
        if cand:
            return cand
        for ext in PROBE_EXTS:
            cand = self._rel(Path(str(base) + ext))
            if cand:
                return cand
        for ext in PROBE_EXTS:
            cand = self._rel(base / f"index{ext}")
            if cand:
                return cand
        return None

    def _match_alias(self, spec: str) -> Path | None:
        for pattern, targets in self.cfg.aliases:
            if pattern.endswith("/*"):
                prefix = pattern[:-1]           # e.g. '@/*' -> '@/'
                if spec.startswith(prefix):
                    rest = spec[len(prefix):]
                    for t in targets:
                        t_base = t[:-2] if t.endswith("/*") else t
                        root = self.cfg.base_url or self.cfg.root
                        hit = self._probe((root / t_base / rest))
                        if hit:
                            return Path(hit)
            elif spec == pattern:
                for t in targets:
                    root = self.cfg.base_url or self.cfg.root
                    hit = self._probe(root / t)
                    if hit:
                        return Path(hit)
        return None

    # -- main ------------------------------------------------------------
    def resolve(self, from_file: str, spec: str) -> Resolution:
        spec = spec.strip()
        if not spec:
            return Resolution("unresolved", reason="empty specifier")

        # strip query/hash suffixes some bundlers allow ('./a.ts?raw')
        spec = spec.split("?")[0].split("#")[0]

        # Node builtins: 'fs', 'fs/promises', 'node:path'
        bare = spec[5:] if spec.startswith("node:") else spec
        if bare.split("/")[0] in NODE_BUILTINS:
            return Resolution("builtin", target=bare.split("/")[0])

        # asset imports (styles, images, fonts, data files): bundler territory
        import os as _os
        ext = _os.path.splitext(spec)[1].lower()
        if ext in ASSET_EXTS:
            return Resolution("asset", target=ext)

        # type declaration imports (.d.ts excluded from walking by design)
        if spec.endswith(".d.ts"):
            return Resolution("asset", target=".d.ts")

        # 1. relative
        if spec.startswith("."):
            base = (self.cfg.root / PurePosixPath(from_file).parent / spec)
            hit = self._probe(Path(base))
            if hit:
                return Resolution("internal", target=hit)
            self.unresolved.append((from_file, spec, "relative path not found"))
            return Resolution("unresolved", reason="relative path not found")

        # 2. tsconfig aliases
        alias_hit = self._match_alias(spec)
        if alias_hit:
            return Resolution("internal", target=alias_hit.as_posix())

        # 3. workspace packages
        parts = spec.split("/")
        pkg_name = "/".join(parts[:2]) if spec.startswith("@") else parts[0]
        if pkg_name in self.cfg.workspace_pkgs:
            sub = "/".join(parts[2:] if spec.startswith("@") else parts[1:])
            entry = Path(self.cfg.workspace_pkgs[pkg_name])
            base = entry.parent / sub if sub else entry
            hit = self._probe(base) or self._probe(entry.parent / "src" / sub if sub else entry)
            if hit:
                return Resolution("internal", target=hit)

        # 4. baseUrl absolute-ish imports ('utils/x' with baseUrl=src)
        if self.cfg.base_url is not None:
            hit = self._probe(self.cfg.base_url / spec)
            if hit:
                return Resolution("internal", target=hit)

        # 5. external dependency: any bare specifier (npm subpaths included:
        #    'roughjs/bin/core', 'react-dom/client', 'firebase/storage')
        if not spec.startswith((".", "/", "@/", "~/")):
            return Resolution("external", target=pkg_name)

        self.unresolved.append((from_file, spec, "alias/relative path not found"))
        return Resolution("unresolved", reason="alias/relative path not found")
