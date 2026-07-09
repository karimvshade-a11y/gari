"""GARI Python language plugin (design Phase 5: parser plugins).

Proves the plugin thesis: the graph engine, metrics, retrieval, and AI layer
are untouched — this module only teaches GARI to read Python.

Parsing: tree-sitter-python -> the same Import/Symbol/ParseResult dataclasses
the TypeScript parser emits.

Export convention (Python has no `export` keyword): a top-level def/class/
assignment is "exported" unless its name starts with `_`. If a module defines
`__all__`, that list wins.

Resolution:
  import a.b.c            -> a/b/c.py | a/b/c/__init__.py (from repo root or src/)
  from pkg import name    -> pkg/name.py if it is a submodule, else pkg/__init__.py
  from . import x         -> relative to the importing file's package
  from ..pkg import y     -> one package up, then down
  stdlib (os, sys, ...)   -> builtin
  anything else bare      -> external (pip package)
"""
from __future__ import annotations
import sys
from pathlib import Path, PurePosixPath

from engine.parser import Import, Symbol, ParseResult

try:
    import tree_sitter_python as tsp
    from tree_sitter import Language, Parser, Node
    _PY = Language(tsp.language())
    _PARSER = Parser(_PY)
    PYTHON_AVAILABLE = True
except Exception:  # grammar not installed — GARI degrades gracefully
    Node = object  # type: ignore
    _PARSER = None
    PYTHON_AVAILABLE = False

STDLIB = set(getattr(sys, "stdlib_module_names", ())) | {"__future__"}

PY_EXTS = [".py"]


def _text(n: Node, src: bytes) -> str:
    return src[n.start_byte:n.end_byte].decode("utf8", errors="replace")


def _first_line(n: Node, src: bytes, limit: int = 200) -> str:
    return _text(n, src).split("\n", 1)[0][:limit]


def parse_python_file(rel_path: str, source: bytes) -> ParseResult:
    tree = _PARSER.parse(source)
    root = tree.root_node
    res = ParseResult(path=rel_path, loc=source.count(b"\n") + 1,
                      parse_ok=not root.has_error)
    dunder_all: set[str] | None = None

    def add_symbol(name: str, kind: str, node: Node, parent: str | None = None):
        exported = not name.startswith("_")
        res.symbols.append(Symbol(
            name=name, kind=kind,
            start_line=node.start_point[0] + 1, end_line=node.end_point[0] + 1,
            exported=exported, signature=_first_line(node, source), parent=parent))
        if exported and parent is None:
            res.exported_names.add(name)

    def handle_import(node: Node):
        line = node.start_point[0] + 1
        if node.type == "import_statement":
            # import a.b, import x as y
            for c in node.children:
                if c.type == "dotted_name":
                    res.imports.append(Import(_text(c, source), [], "static", line))
                elif c.type == "aliased_import":
                    dn = c.child_by_field_name("name")
                    if dn is not None:
                        res.imports.append(Import(_text(dn, source), [], "static", line))
        elif node.type == "import_from_statement":
            # from X import a, b   |   from . import x   |   from ..p import y
            module = ""
            names: list[str] = []
            seen_import_kw = False
            for c in node.children:
                if c.type == "import":
                    seen_import_kw = True
                elif c.type == "relative_import":
                    module = _text(c, source)  # e.g. '.', '..', '..pkg'
                elif c.type == "dotted_name":
                    if not seen_import_kw and not module:
                        module = _text(c, source)
                    else:
                        names.append(_text(c, source).split(".")[0])
                elif c.type == "aliased_import":
                    dn = c.child_by_field_name("name")
                    if dn is not None:
                        names.append(_text(dn, source).split(".")[0])
                elif c.type == "wildcard_import":
                    names.append("*")
            res.imports.append(Import(module, names, "static", line))

    def visit(node: Node, top: bool):
        t = node.type
        if t in ("import_statement", "import_from_statement"):
            handle_import(node)
            return
        if t == "decorated_definition":
            inner = node.child_by_field_name("definition")
            if inner is not None:
                visit(inner, top)
            return
        if t == "function_definition":
            name_node = node.child_by_field_name("name")
            if name_node is not None and top:
                add_symbol(_text(name_node, source), "function", node)
            return  # don't descend into nested defs
        if t == "class_definition":
            name_node = node.child_by_field_name("name")
            if name_node is None:
                return
            cname = _text(name_node, source)
            if top:
                add_symbol(cname, "class", node)
                body = node.child_by_field_name("body")
                if body is not None:
                    for m in body.children:
                        target = m
                        if m.type == "decorated_definition":
                            target = m.child_by_field_name("definition") or m
                        if target.type == "function_definition":
                            mn = target.child_by_field_name("name")
                            if mn is not None:
                                add_symbol(_text(mn, source), "method", target, parent=cname)
            return
        if t == "expression_statement" and top:
            for c in node.children:
                if c.type == "assignment":
                    left = c.child_by_field_name("left")
                    if left is not None and left.type == "identifier":
                        vname = _text(left, source)
                        if vname == "__all__":
                            nonlocal_all = [s.strip("'\" ") for s in
                                            _text(c, source).split("[")[-1].rstrip("] \n").split(",")]
                            nonlocal dunder_all
                            dunder_all = {s for s in nonlocal_all if s}
                        else:
                            add_symbol(vname, "variable", c)
            return
        for c in node.children:
            visit(c, top and node.type == "module")

    visit(root, True)
    if dunder_all is not None:
        res.exported_names = dunder_all
        for s in res.symbols:
            if s.parent is None:
                s.exported = s.name in dunder_all
    return res


class PyResolver:
    """Maps Python module specifiers to repo files."""

    def __init__(self, root: Path, known_files: set[str]):
        self.root = Path(root)
        self.known = known_files
        self.unresolved: list[tuple[str, str, str]] = []
        # source roots: repo root, plus src/ if present
        self.src_roots = [""]
        if (self.root / "src").is_dir():
            self.src_roots.append("src")

    def _exists(self, rel: str) -> str | None:
        return rel if rel in self.known else None

    def _module_to_file(self, dotted: str) -> str | None:
        parts = dotted.split(".")
        for sr in self.src_roots:
            base = "/".join(([sr] if sr else []) + parts)
            hit = self._exists(base + ".py") or self._exists(base + "/__init__.py")
            if hit:
                return hit
        return None

    def resolve(self, from_file: str, spec: str, names: list[str]):
        """Returns list of (status, target). One import may yield several
        edges: `from pkg import a, b` links to pkg/a.py and pkg/b.py."""
        spec = spec.strip()
        results: list[tuple[str, str]] = []

        if spec.startswith("."):  # relative
            dots = len(spec) - len(spec.lstrip("."))
            rest = spec[dots:]
            pkg_dir = PurePosixPath(from_file).parent
            for _ in range(dots - 1):
                pkg_dir = pkg_dir.parent
            base = str(pkg_dir) if str(pkg_dir) != "." else ""
            dotted_base = base.replace("/", ".")
            full = ".".join(x for x in (dotted_base, rest) if x)
            targets = self._targets_for(full, names)
            if targets:
                return [("internal", t) for t in targets]
            self.unresolved.append((from_file, spec, "relative module not found"))
            return [("unresolved", spec)]

        top = spec.split(".")[0]
        if top in STDLIB:
            return [("builtin", top)]

        targets = self._targets_for(spec, names)
        if targets:
            return [("internal", t) for t in targets]
        return [("external", top)]

    def _targets_for(self, dotted: str, names: list[str]) -> list[str]:
        out: list[str] = []
        if dotted:
            base = self._module_to_file(dotted)
            # `from pkg import name` where name is itself a submodule
            for n in names:
                if n and n != "*":
                    sub = self._module_to_file(f"{dotted}.{n}")
                    if sub:
                        out.append(sub)
            if base and (not out or not base.endswith("/__init__.py") or not names):
                out.append(base)
            elif base and out == []:
                out.append(base)
            elif base and base not in out and not all(
                    self._module_to_file(f"{dotted}.{n}") for n in names if n != "*"):
                out.append(base)
        else:
            for n in names:
                if n and n != "*":
                    sub = self._module_to_file(n)
                    if sub:
                        out.append(sub)
        return list(dict.fromkeys(out))
