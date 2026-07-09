"""GARI Java language plugin.

Java's import model is refreshingly literal: `import com.romraider.maps.Table`
names a fully-qualified class, and the file lives at .../com/romraider/maps/
Table.java under some source root. So the resolver builds an FQN map from
each file's own `package` declaration + filename — no path guessing needed.

Conventions:
  exported  = top-level type with a `public` modifier
  builtin   = java.* javax.* jakarta.* jdk.* sun.* com.sun.*
  wildcard  = `import com.x.*` links to every indexed file in that package (capped)
Known gap (documented): same-package classes need no import in Java, so those
implicit edges are not captured. Explicit imports and cross-package coupling —
the architecture signal — are.
"""
from __future__ import annotations
from pathlib import PurePosixPath

from engine.parser import Import, Symbol, ParseResult

try:
    import tree_sitter_java as tsj
    from tree_sitter import Language, Parser, Node
    _JAVA = Language(tsj.language())
    _PARSER = Parser(_JAVA)
    JAVA_AVAILABLE = True
except Exception:
    Node = object  # type: ignore
    _PARSER = None
    JAVA_AVAILABLE = False

JAVA_BUILTIN_PREFIXES = ("java.", "javax.", "jakarta.", "jdk.", "sun.", "com.sun.")
WILDCARD_EDGE_CAP = 50


def _text(n, src: bytes) -> str:
    return src[n.start_byte:n.end_byte].decode("utf8", errors="replace")


def _first_line(n, src: bytes, limit: int = 200) -> str:
    return _text(n, src).split("\n", 1)[0][:limit]


def _is_public(node, src: bytes) -> bool:
    for c in node.children:
        if c.type == "modifiers":
            return "public" in _text(c, src)
    return False


def parse_java_file(rel_path: str, source: bytes) -> ParseResult:
    tree = _PARSER.parse(source)
    root = tree.root_node
    res = ParseResult(path=rel_path, loc=source.count(b"\n") + 1,
                      parse_ok=not root.has_error)
    res.java_package = ""  # dynamic attr, read by JavaResolver

    def add_symbol(name, kind, node, exported, parent=None):
        res.symbols.append(Symbol(
            name=name, kind=kind,
            start_line=node.start_point[0] + 1, end_line=node.end_point[0] + 1,
            exported=exported, signature=_first_line(node, source), parent=parent))
        if exported and parent is None:
            res.exported_names.add(name)

    def handle_type(node, kind_name):
        name_node = node.child_by_field_name("name")
        if name_node is None:
            return
        tname = _text(name_node, source)
        add_symbol(tname, kind_name, node, _is_public(node, source))
        body = node.child_by_field_name("body")
        if body is None:
            return
        for m in body.children:
            if m.type == "method_declaration":
                mn = m.child_by_field_name("name")
                if mn is not None:
                    add_symbol(_text(mn, source), "method", m,
                               _is_public(m, source), parent=tname)
            elif m.type in ("class_declaration", "interface_declaration",
                            "enum_declaration", "record_declaration"):
                handle_type(m, "class")  # nested types

    for node in root.children:
        t = node.type
        if t == "package_declaration":
            for c in node.children:
                if c.type in ("scoped_identifier", "identifier"):
                    res.java_package = _text(c, source)
        elif t == "import_declaration":
            line = node.start_point[0] + 1
            dotted, wildcard = "", False
            for c in node.children:
                if c.type in ("scoped_identifier", "identifier"):
                    dotted = _text(c, source)
                elif c.type == "asterisk":
                    wildcard = True
            if dotted:
                res.imports.append(Import(dotted + (".*" if wildcard else ""),
                                          [], "static", line))
        elif t == "class_declaration":
            handle_type(node, "class")
        elif t == "interface_declaration":
            handle_type(node, "interface")
        elif t == "enum_declaration":
            handle_type(node, "enum")
        elif t == "record_declaration":
            handle_type(node, "class")
    return res


class JavaResolver:
    def __init__(self):
        self.fqn_map: dict[str, str] = {}       # com.x.Table -> path/to/Table.java
        self.package_files: dict[str, list[str]] = {}
        self.unresolved: list[tuple[str, str, str]] = []

    def register(self, rel_path: str, package: str):
        stem = PurePosixPath(rel_path).stem
        fqn = f"{package}.{stem}" if package else stem
        self.fqn_map[fqn] = rel_path
        self.package_files.setdefault(package, []).append(rel_path)

    def resolve(self, from_file: str, spec: str) -> list[tuple[str, str]]:
        if spec.startswith(JAVA_BUILTIN_PREFIXES):
            return [("builtin", spec.split(".")[0])]
        if spec.endswith(".*"):
            pkg = spec[:-2]
            members = [f for f in self.package_files.get(pkg, []) if f != from_file]
            if members:
                return [("internal", f) for f in members[:WILDCARD_EDGE_CAP]]
            return [("external", pkg)]
        hit = self.fqn_map.get(spec)
        if hit is None and spec.count(".") >= 2:
            # inner-class import: com.x.Outer.Inner -> com.x.Outer
            hit = self.fqn_map.get(spec.rsplit(".", 1)[0])
        if hit:
            return [("internal", hit)] if hit != from_file else []
        return [("external", spec.rsplit(".", 1)[0] if "." in spec else spec)]
