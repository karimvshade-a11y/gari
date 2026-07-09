"""GARI parser — Tree-sitter extraction of imports, exports, symbols.

Deterministic AST walking (no query-language dependency, stable across
tree-sitter versions). Handles .ts/.js via the TypeScript grammar and
.tsx/.jsx via the TSX grammar.
"""
from __future__ import annotations
from dataclasses import dataclass, field

import tree_sitter_typescript as tst
from tree_sitter import Language, Parser, Node

_TS = Language(tst.language_typescript())
_TSX = Language(tst.language_tsx())
_PARSER_TS = Parser(_TS)
_PARSER_TSX = Parser(_TSX)


@dataclass
class Import:
    source: str                 # raw specifier, e.g. './utils/crypto' or '@/lib/db'
    names: list[str]            # imported bindings ([] for side-effect imports)
    kind: str                   # 'static' | 'reexport' | 'dynamic' | 'require'
    line: int


@dataclass
class Symbol:
    name: str
    kind: str                   # function|class|method|interface|type|enum|component|hook|variable
    start_line: int
    end_line: int
    exported: bool
    signature: str
    parent: str | None = None   # class name for methods


@dataclass
class ParseResult:
    path: str
    loc: int
    imports: list[Import] = field(default_factory=list)
    symbols: list[Symbol] = field(default_factory=list)
    exported_names: set[str] = field(default_factory=set)
    parse_ok: bool = True


def _text(node: Node, src: bytes) -> str:
    return src[node.start_byte:node.end_byte].decode("utf8", errors="replace")


def _string_value(node: Node, src: bytes) -> str | None:
    """Extract the fragment of a string literal node."""
    if node is None:
        return None
    if node.type == "string":
        for c in node.children:
            if c.type == "string_fragment":
                return _text(c, src)
        return ""
    return None


def _first_line(node: Node, src: bytes, limit: int = 200) -> str:
    t = _text(node, src)
    return t.split("\n", 1)[0][:limit]


def _import_names(clause: Node, src: bytes) -> list[str]:
    names: list[str] = []
    for c in clause.children:
        if c.type == "identifier":                       # default import
            names.append(_text(c, src))
        elif c.type == "namespace_import":               # * as ns
            for cc in c.children:
                if cc.type == "identifier":
                    names.append(_text(cc, src))
        elif c.type == "named_imports":
            for spec in c.children:
                if spec.type == "import_specifier":
                    ident = spec.child_by_field_name("name")
                    if ident is not None:
                        names.append(_text(ident, src))
    return names


def _classify_fn(name: str, is_tsx: bool, body_has_jsx: bool) -> str:
    if name[:3] == "use" and len(name) > 3 and name[3].isupper():
        return "hook"
    if name and name[0].isupper() and (is_tsx or body_has_jsx):
        return "component"
    return "function"


def _has_jsx(node: Node) -> bool:
    stack = [node]
    while stack:
        n = stack.pop()
        if n.type in ("jsx_element", "jsx_self_closing_element", "jsx_fragment"):
            return True
        stack.extend(n.children)
    return False


def parse_file(rel_path: str, source: bytes) -> ParseResult:
    is_tsx = rel_path.endswith((".tsx", ".jsx"))
    parser = _PARSER_TSX if is_tsx else _PARSER_TS
    tree = parser.parse(source)
    root = tree.root_node
    res = ParseResult(path=rel_path, loc=source.count(b"\n") + 1,
                      parse_ok=not root.has_error)

    def add_symbol(name: str, kind: str, node: Node, exported: bool, parent: str | None = None):
        res.symbols.append(Symbol(
            name=name, kind=kind,
            start_line=node.start_point[0] + 1,
            end_line=node.end_point[0] + 1,
            exported=exported,
            signature=_first_line(node, source),
            parent=parent,
        ))
        if exported and parent is None:
            res.exported_names.add(name)

    def handle_declaration(decl: Node, exported: bool):
        t = decl.type
        name_node = decl.child_by_field_name("name")
        name = _text(name_node, source) if name_node is not None else None
        if t == "function_declaration" and name:
            add_symbol(name, _classify_fn(name, is_tsx, _has_jsx(decl)), decl, exported)
        elif t == "class_declaration" and name:
            add_symbol(name, "class", decl, exported)
            body = decl.child_by_field_name("body")
            if body is not None:
                for m in body.children:
                    if m.type == "method_definition":
                        mn = m.child_by_field_name("name")
                        if mn is not None:
                            add_symbol(_text(mn, source), "method", m, exported, parent=name)
        elif t == "interface_declaration" and name:
            add_symbol(name, "interface", decl, exported)
        elif t == "type_alias_declaration" and name:
            add_symbol(name, "type", decl, exported)
        elif t == "enum_declaration" and name:
            add_symbol(name, "enum", decl, exported)
        elif t in ("lexical_declaration", "variable_declaration"):
            for d in decl.children:
                if d.type != "variable_declarator":
                    continue
                vn = d.child_by_field_name("name")
                val = d.child_by_field_name("value")
                if vn is None or vn.type != "identifier":
                    continue
                vname = _text(vn, source)
                if val is not None and val.type in ("arrow_function", "function_expression", "function"):
                    add_symbol(vname, _classify_fn(vname, is_tsx, _has_jsx(val)), d, exported)
                else:
                    if exported:
                        add_symbol(vname, "variable", d, exported)

    def visit(node: Node):
        t = node.type
        if t == "import_statement":
            src_node = node.child_by_field_name("source")
            spec = _string_value(src_node, source)
            if spec is not None:
                clause = next((c for c in node.children if c.type == "import_clause"), None)
                names = _import_names(clause, source) if clause is not None else []
                res.imports.append(Import(spec, names, "static", node.start_point[0] + 1))
            return
        if t == "export_statement":
            src_node = node.child_by_field_name("source")
            spec = _string_value(src_node, source)
            if spec is not None:  # re-export: export {x} from '...' / export * from '...'
                names = []
                for c in node.children:
                    if c.type == "export_clause":
                        for s in c.children:
                            if s.type == "export_specifier":
                                n = s.child_by_field_name("name")
                                if n is not None:
                                    names.append(_text(n, source))
                res.imports.append(Import(spec, names, "reexport", node.start_point[0] + 1))
                for n in names or ["*"]:
                    res.exported_names.add(n)
                return
            decl = node.child_by_field_name("declaration")
            if decl is not None:
                handle_declaration(decl, exported=True)
            else:  # export { a, b }
                for c in node.children:
                    if c.type == "export_clause":
                        for s in c.children:
                            if s.type == "export_specifier":
                                n = s.child_by_field_name("name")
                                if n is not None:
                                    res.exported_names.add(_text(n, source))
            return
        if t == "call_expression":
            fn = node.child_by_field_name("function")
            args = node.child_by_field_name("arguments")
            if fn is not None and args is not None:
                fname = _text(fn, source)
                if fname in ("require", "import"):
                    for a in args.children:
                        spec = _string_value(a, source)
                        if spec:
                            kind = "require" if fname == "require" else "dynamic"
                            res.imports.append(Import(spec, [], kind, node.start_point[0] + 1))
            # keep walking: call args can contain functions
        if t in ("function_declaration", "class_declaration", "interface_declaration",
                 "type_alias_declaration", "enum_declaration", "lexical_declaration",
                 "variable_declaration") and node.parent is not None \
                and node.parent.type == "program":
            handle_declaration(node, exported=False)

        for c in node.children:
            visit(c)

    visit(root)
    return res
