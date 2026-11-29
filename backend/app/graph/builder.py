"""Build a repository knowledge graph from per-file extractions.

Resolution confidence
- ``exact``      name bound in the same file or explicitly imported by name
- ``qualified``  resolved through a module/class qualifier (``mod.func``, ``self.method``)
- ``heuristic``  unique name match elsewhere in the repository (not verified)
- unresolved     not turned into an edge; kept on the caller as ``unresolved_calls``
"""
from __future__ import annotations

import posixpath
import re
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import PurePosixPath

from app.graph.model import (
    CALLABLE_KINDS, SYMBOL_KIND_TO_NODE, TYPE_KINDS, Edge, GraphData, Node, stable_id,
)
from app.parsers.base import ExtractedSymbol, FileExtraction

JS_EXTS = [".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", ".d.ts"]
COMMON_NOISE = {
    "print", "len", "str", "int", "float", "bool", "dict", "list", "set", "tuple", "range", "isinstance",
    "super", "getattr", "setattr", "hasattr", "type", "open", "sorted", "enumerate", "zip", "map", "filter",
    "min", "max", "sum", "any", "all", "repr", "console.log", "console.error", "console.warn", "require",
    "JSON.stringify", "JSON.parse", "Object.keys", "Object.assign", "Array.isArray", "Promise.all",
    "setTimeout", "parseInt", "String", "Number", "Boolean", "Error", "Date", "Map", "Set", "fmt.Println",
    "fmt.Sprintf", "fmt.Errorf", "println!", "format!", "vec!", "panic!", "assert!", "assert_eq!",
}


@dataclass
class FileRecord:
    path: str
    language: str | None
    line_count: int
    extraction: FileExtraction


@dataclass
class _Target:
    kind: str  # symbol | file | external
    id: str
    file: str | None = None


@dataclass
class _Ctx:
    repo_id: str
    graph: GraphData = field(default_factory=GraphData)
    files: dict[str, FileRecord] = field(default_factory=dict)
    file_ids: dict[str, str] = field(default_factory=dict)
    sym_ids: dict[tuple[str, str], str] = field(default_factory=dict)  # (path, qualname) -> id
    sym_kind: dict[str, str] = field(default_factory=dict)
    top_level: dict[str, dict[str, str]] = field(default_factory=lambda: defaultdict(dict))  # path -> name -> id
    members: dict[str, dict[str, str]] = field(default_factory=lambda: defaultdict(dict))  # class id -> name -> id
    bases: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    by_name: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))
    py_modules: dict[str, list[str]] = field(default_factory=lambda: defaultdict(list))  # dotted suffix -> paths
    local: dict[str, dict[str, _Target]] = field(default_factory=lambda: defaultdict(dict))
    external_ids: dict[str, str] = field(default_factory=dict)
    endpoint_routes: list[tuple[str, re.Pattern, str]] = field(default_factory=list)
    attr_types: dict[str, dict[str, str]] = field(default_factory=dict)  # class id -> attr -> type expr

    def nid(self, kind: str, key: str) -> str:
        return stable_id(self.repo_id, kind, key)


# ------------------------------------------------------------------ helpers

def python_module_name(path: str) -> str:
    p = PurePosixPath(path)
    parts = list(p.with_suffix("").parts)
    if parts and parts[-1] == "__init__":
        parts = parts[:-1]
    return ".".join(parts)


_PARAM_SEGMENT = re.compile(r"^(\{[^}]+\}|:[A-Za-z_]\w*\??|<[^>]+>|\[[^\]]+\]|\*)$")


def _route_regex(route: str) -> re.Pattern:
    segments = [s for s in route.strip("/").split("/") if s]
    parts = ["[^/]+" if _PARAM_SEGMENT.match(s) else re.escape(s) for s in segments]
    return re.compile("^/" + "/".join(parts) + "/?$")


def _external_name(module: str, language: str | None) -> str:
    if language in {"javascript", "typescript", "tsx"}:
        if module.startswith("@"):
            return "/".join(module.split("/")[:2])
        return module.split("/")[0]
    if language == "go":
        return "/".join(module.split("/")[:3]) if "." in module.split("/")[0] else module.split("/")[0]
    return module.split(".")[0].split("/")[0].split("::")[0]


class GraphBuilder:
    def __init__(self, repo_id: str, repo_name: str, records: list[FileRecord]):
        self.ctx = _Ctx(repo_id=repo_id)
        self.repo_name = repo_name
        for r in records:
            self.ctx.files[r.path] = r

    # ============================================================== public
    def build(self) -> GraphData:
        self._structure()
        self._symbols()
        self._module_index()
        self._local_tables()
        self._imports()
        self._inheritance()
        self._calls_and_effects()
        self._tests_by_convention()
        self._module_dependencies()
        return self.ctx.graph

    # ============================================================== structure
    def _structure(self) -> None:
        c, g = self.ctx, self.ctx.graph
        repo_node = g.add_node(Node(c.nid("Repository", "repo"), "Repository", self.repo_name))
        dirs: set[str] = set()
        for path in c.files:
            parent = posixpath.dirname(path)
            while parent:
                dirs.add(parent)
                parent = posixpath.dirname(parent)
        for d in sorted(dirs):
            node = g.add_node(Node(c.nid("Directory", d), "Directory", d.rsplit("/", 1)[-1], file_path=d, props={"path": d}))
            parent = posixpath.dirname(d)
            g.add_edge(Edge(c.nid("Directory", parent) if parent else repo_node.id, node.id, "CONTAINS", method="scan"))
        code_dirs: dict[str, set[str]] = defaultdict(set)
        for path, rec in c.files.items():
            fid = c.nid("File", path)
            c.file_ids[path] = fid
            ex = rec.extraction
            props = {"language": rec.language, "lines": rec.line_count, "path": path,
                     "doc": (ex.module_doc or "")[:500] or None, "parse_errors": ex.errors[:3] or None,
                     "partial": ex.partial or None}
            if rec.language == "python":
                props["module"] = python_module_name(path)
            g.add_node(Node(fid, "File", path.rsplit("/", 1)[-1], file_path=path, props=props))
            parent = posixpath.dirname(path)
            g.add_edge(Edge(c.nid("Directory", parent) if parent else repo_node.id, fid, "CONTAINS", method="scan"))
            if ex.symbols and rec.language not in {"json", "yaml", "markdown", "toml", "css", "html"}:
                code_dirs[parent].add(rec.language or "")
        for d, langs in code_dirs.items():
            mid = c.nid("Module", d or ".")
            g.add_node(Node(mid, "Module", (d.replace("/", ".") or self.repo_name), file_path=d or None,
                            props={"path": d, "languages": sorted(l for l in langs if l)}))
            g.add_edge(Edge(c.nid("Directory", d) if d else repo_node.id, mid, "DEFINES", method="scan"))

    # ============================================================== symbols
    def _symbols(self) -> None:
        c, g = self.ctx, self.ctx.graph
        for path, rec in c.files.items():
            fid = c.file_ids[path]
            seen: dict[str, int] = defaultdict(int)
            # assign ids first so parents resolve regardless of order
            for sym in rec.extraction.symbols:
                if sym.kind == "doc_section":
                    continue
                seen[sym.qualified_name] += 1
                key_q = sym.qualified_name if seen[sym.qualified_name] == 1 else f"{sym.qualified_name}@{seen[sym.qualified_name]}"
                node_kind = SYMBOL_KIND_TO_NODE.get(sym.kind, "Variable")
                sid = c.nid(node_kind, f"{path}|{key_q}")
                c.sym_ids.setdefault((path, sym.qualified_name), sid)
                c.sym_kind[sid] = node_kind
                sym.meta["_id"] = sid
            for sym in rec.extraction.symbols:
                if sym.kind == "doc_section":
                    continue
                sid = sym.meta["_id"]
                node_kind = c.sym_kind[sid]
                props = {
                    "qualified_name": sym.qualified_name, "symbol_kind": sym.kind, "start_line": sym.start_line,
                    "end_line": sym.end_line, "signature": sym.signature, "doc": (sym.docstring or "")[:400] or None,
                    "language": rec.language,
                }
                for k in ("http_methods", "route", "table", "bases", "is_async", "framework", "handler"):
                    if sym.meta.get(k) not in (None, [], ""):
                        props[k] = sym.meta[k]
                if sym.kind == "schema":
                    props["role"] = "schema"
                if sym.kind == "test_class":
                    props["role"] = "test_suite"
                if sym.kind == "config":
                    props["role"] = "config"
                g.add_node(Node(sid, node_kind, sym.name, file_path=path, props=props))
                parent_id = c.sym_ids.get((path, sym.parent)) if sym.parent else None
                g.add_edge(Edge(parent_id or fid, sid, "DEFINES", file_path=path, line=sym.start_line))
                if parent_id and c.sym_kind.get(parent_id) in TYPE_KINDS | {"Class"}:
                    c.members[parent_id][sym.name] = sid
                if not sym.parent:
                    c.top_level[path][sym.name] = sid
                if sym.meta.get("attr_types"):
                    c.attr_types[sid] = sym.meta["attr_types"]
                if node_kind in CALLABLE_KINDS | TYPE_KINDS:
                    c.by_name[sym.name].append(sid)
                if sym.kind == "endpoint":
                    self._endpoint(sym, sid, path)
                if sym.kind == "table":
                    tid = self._table(sym.name)
                    g.add_edge(Edge(sid, tid, "DEFINES", file_path=path, line=sym.start_line, method="sql"))
                if sym.kind == "db_model" and sym.meta.get("table"):
                    g.add_edge(Edge(sid, self._table(str(sym.meta["table"])), "USES", file_path=path,
                                    line=sym.start_line, props={"mapping": "__tablename__"}))
            for name in rec.extraction.exports:
                sid = c.top_level[path].get(name)
                if sid:
                    g.add_edge(Edge(fid, sid, "EXPORTS", file_path=path))
            for var, line in rec.extraction.env_vars:
                vid = c.nid("Variable", f"env:{var}")
                g.add_node(Node(vid, "Variable", var, props={"role": "env_var"}))
                g.add_edge(Edge(fid, vid, "REFERENCES", file_path=path, line=line, props={"env": True}))
            for table, op, line in rec.extraction.tables:
                if op == "define":
                    continue
                tid = self._table(table)
                g.add_edge(Edge(fid, tid, "READS_FROM" if op == "read" else "WRITES_TO", file_path=path, line=line, method="sql"))

    def _endpoint(self, sym: ExtractedSymbol, sid: str, path: str) -> None:
        c, g = self.ctx, self.ctx.graph
        methods = sym.meta.get("http_methods") or ["ANY"]
        route = sym.meta.get("route") or ""
        label = f"{'|'.join(methods)} {route}".strip()
        eid = c.nid("ApiEndpoint", f"{path}|{label}|{sym.start_line if sym.qualified_name.startswith('route:') else sym.qualified_name}")
        g.add_node(Node(eid, "ApiEndpoint", label, file_path=path, props={
            "http_methods": methods, "route": route, "start_line": sym.start_line, "end_line": sym.end_line,
            "framework": sym.meta.get("framework"), "handler_symbol": sym.qualified_name,
        }))
        g.add_edge(Edge(c.file_ids[path], eid, "EXPOSES", file_path=path, line=sym.start_line))
        if not sym.qualified_name.startswith("route:"):
            g.add_edge(Edge(sid, eid, "HANDLES", file_path=path, line=sym.start_line, method="decorator"))
        sym.meta["_endpoint_id"] = eid
        if route:
            c.endpoint_routes.append((route, _route_regex(route), eid))

    def _table(self, name: str) -> str:
        c = self.ctx
        clean = name.split(".")[-1].strip('`"[]').lower()
        tid = c.nid("DatabaseTable", clean)
        c.graph.add_node(Node(tid, "DatabaseTable", clean))
        return tid

    def _external(self, name: str, language: str | None) -> str:
        c = self.ctx
        if name in c.external_ids:
            return c.external_ids[name]
        xid = c.nid("ExternalDependency", name)
        c.graph.add_node(Node(xid, "ExternalDependency", name, props={"ecosystem": language}))
        c.external_ids[name] = xid
        return xid

    # ============================================================== module resolution
    def _module_index(self) -> None:
        c = self.ctx
        for path, rec in c.files.items():
            if rec.language == "python":
                mod = python_module_name(path)
                parts = mod.split(".")
                for i in range(len(parts)):
                    c.py_modules[".".join(parts[i:])].append(path)

    def _resolve_python_module(self, module: str, importer: str, level: int) -> str | None:
        c = self.ctx
        if level:
            pkg = python_module_name(importer)
            if not importer.endswith("__init__.py"):
                pkg = pkg.rsplit(".", 1)[0] if "." in pkg else ""
            base_parts = pkg.split(".") if pkg else []
            if level > 1:
                base_parts = base_parts[: len(base_parts) - (level - 1)]
            full = ".".join([*base_parts, module] if module else base_parts)
            # relative imports are anchored to the importer's location: exact dotted match only
            return next((p for p in c.py_modules.get(full, []) if python_module_name(p) == full), None)
        candidates = c.py_modules.get(module, [])
        if not candidates:
            return None
        if len(candidates) == 1:
            return candidates[0]
        # prefer the candidate sharing the longest directory prefix with the importer
        def score(p: str) -> int:
            return len(posixpath.commonpath([p, importer])) if posixpath.dirname(p) and posixpath.dirname(importer) else 0
        return max(candidates, key=score)

    def _resolve_path_import(self, module: str, importer: str, exts: list[str]) -> str | None:
        c = self.ctx
        base_dir = posixpath.dirname(importer)
        candidates: list[str] = []
        if module.startswith("."):
            joined = posixpath.normpath(posixpath.join(base_dir, module))
            candidates.append(joined)
        elif module.startswith(("@/", "~/")):
            candidates += [f"src/{module[2:]}", module[2:]]
            # also any directory ending with /src
            for p in c.files:
                if "/src/" in p:
                    root = p.split("/src/")[0]
                    candidates.append(f"{root}/src/{module[2:]}")
                    break
        else:
            return None
        for cand in candidates:
            if cand in c.files:
                return cand
            for ext in exts:
                if cand + ext in c.files:
                    return cand + ext
            for ext in exts:
                if f"{cand}/index{ext}" in c.files:
                    return f"{cand}/index{ext}"
        return None

    def _suffix_file(self, suffix: str, exts: list[str]) -> str | None:
        matches = [p for p in self.ctx.files if any(p.endswith(suffix + e) or p == suffix + e for e in exts)]
        if len(matches) == 1:
            return matches[0]
        return matches[0] if matches else None

    def _resolve_import_file(self, rec: FileRecord, imp) -> str | list[str] | None:
        lang = rec.language
        path = rec.path
        mod = imp.module
        if lang == "python":
            return self._resolve_python_module(mod, path, imp.level)
        if lang in {"javascript", "typescript", "tsx"}:
            return self._resolve_path_import(mod, path, JS_EXTS)
        if lang == "html":
            if mod.startswith(("http:", "https:", "//")):
                return None
            target = posixpath.normpath(posixpath.join(posixpath.dirname(path), mod.lstrip("/"))) if not mod.startswith("/") else mod.lstrip("/")
            return target if target in self.ctx.files else self._suffix_file(mod.lstrip("./").rsplit(".", 1)[0], ["." + mod.rsplit(".", 1)[-1]])
        if lang == "css":
            return self._resolve_path_import(mod if mod.startswith(".") else "./" + mod, path, [".css", ".scss"])
        if lang in {"c", "cpp"}:
            local = posixpath.normpath(posixpath.join(posixpath.dirname(path), mod))
            if local in self.ctx.files:
                return local
            return self._suffix_file(mod.rsplit(".", 1)[0], ["." + mod.rsplit(".", 1)[-1]]) if "." in mod else None
        if lang == "java":
            if imp.is_wildcard:
                d = mod.replace(".", "/")
                files = [p for p in self.ctx.files if posixpath.dirname(p).endswith(d) and p.endswith(".java")]
                return files[:25] or None
            name = imp.names[0][0] if imp.names else ""
            return self._suffix_file(f"{mod.replace('.', '/')}/{name}", [".java"])
        if lang == "go":
            parts = mod.split("/")
            for i in range(len(parts)):
                suffix = "/".join(parts[i:])
                files = [p for p in self.ctx.files if p.endswith(".go") and (posixpath.dirname(p) == suffix or posixpath.dirname(p).endswith("/" + suffix))]
                if files:
                    return files[:25]
            return None
        if lang == "rust":
            parts = [p for p in mod.split(".") if p not in {"crate", "self", "super"}]
            if not mod.startswith(("crate", "self", "super")):
                return None
            for i in range(len(parts), 0, -1):
                stem = "/".join(parts[:i])
                hit = self._suffix_file(stem, [".rs", "/mod.rs"])
                if hit:
                    return hit
            return None
        if lang == "php":
            name = imp.names[0][0] if imp.names else ""
            return self._suffix_file(f"{mod.replace('.', '/')}/{name}".strip("/"), [".php"])
        if lang == "ruby":
            if mod.startswith("./"):
                return self._resolve_path_import(mod, path, [".rb"])
            return self._suffix_file(mod, [".rb"])
        if lang == "csharp":
            return None
        return None

    def _is_external(self, rec: FileRecord, imp) -> bool:
        lang, mod = rec.language, imp.module
        if lang == "python":
            return imp.level == 0 and bool(mod)
        if lang in {"javascript", "typescript", "tsx"}:
            return not mod.startswith((".", "/", "@/", "~/"))
        if lang == "java":
            return mod.startswith(("java.", "javax.", "org.", "com.", "io.", "jakarta.", "android.", "kotlin."))
        if lang == "go":
            return True
        if lang == "rust":
            return not mod.startswith(("crate", "self", "super"))
        if lang in {"c", "cpp"}:
            return imp.level == 0
        if lang in {"csharp", "php", "ruby"}:
            return True
        return False

    # ============================================================== per-file name tables
    def _local_tables(self) -> None:
        c = self.ctx
        for path, rec in c.files.items():
            table = c.local[path]
            for name, sid in c.top_level[path].items():
                table[name] = _Target("symbol", sid, path)

    def _imports(self) -> None:
        c, g = self.ctx, self.ctx.graph
        for path, rec in c.files.items():
            fid = c.file_ids[path]
            table = c.local[path]
            for imp in rec.extraction.imports:
                target = self._resolve_import_file(rec, imp)
                if rec.language == "json":  # package.json dependency list
                    xid = self._external(_external_name(imp.module, "javascript"), "javascript")
                    pkg_id = next((s for q, s in c.top_level[path].items() if c.sym_kind.get(s) == "Package"), None)
                    g.add_edge(Edge(pkg_id or fid, xid, "DEPENDS_ON", file_path=path, line=imp.line, method="manifest"))
                    continue
                targets = target if isinstance(target, list) else ([target] if target else [])
                targets = [t for t in targets if t != path]
                if targets:
                    for tpath in targets:
                        tid = c.file_ids[tpath]
                        g.add_edge(Edge(fid, tid, "IMPORTS", file_path=path, line=imp.line,
                                        resolution="exact" if len(targets) == 1 else "qualified",
                                        props={"module": imp.module, "names": [n for n, _ in imp.names][:20]}))
                    self._bind_import_names(rec, imp, targets, table)
                elif self._is_external(rec, imp):
                    # python: a non-relative import that doesn't resolve to a repo file is external
                    ext = _external_name(imp.module, rec.language)
                    if rec.language == "python" and ext in c.py_modules:
                        # first segment is a repo package but submodule not found
                        self._unresolved_import(fid, path, imp)
                        continue
                    xid = self._external(ext, rec.language)
                    g.add_edge(Edge(fid, xid, "IMPORTS", file_path=path, line=imp.line, method="ast",
                                    props={"module": imp.module, "names": [n for n, _ in imp.names][:20]}))
                    for orig, alias in imp.names:
                        table.setdefault(alias, _Target("external", xid))
                    if not imp.names:
                        table.setdefault(imp.module.split(".")[0] if rec.language == "python" else imp.module.rsplit("/", 1)[-1], _Target("external", xid))
                else:
                    self._unresolved_import(fid, path, imp)

    def _unresolved_import(self, fid: str, path: str, imp) -> None:
        c, g = self.ctx, self.ctx.graph
        iid = c.nid("Import", f"{path}|{imp.module}|{imp.level}")
        g.add_node(Node(iid, "Import", ("." * imp.level) + imp.module, file_path=path,
                        props={"resolution": "unresolved", "line": imp.line}))
        g.add_edge(Edge(fid, iid, "IMPORTS", file_path=path, line=imp.line, resolution="unresolved"))

    def _bind_import_names(self, rec: FileRecord, imp, targets: list[str], table: dict[str, _Target]) -> None:
        c = self.ctx
        lang = rec.language
        if lang == "python":
            tpath = targets[0]
            if not imp.names:
                # import a.b.c  → binds "a.b.c" (and "a" as namespace head)
                table[imp.module] = _Target("file", c.file_ids[tpath], tpath)
                return
            for orig, alias in imp.names:
                if orig == alias and imp.module and len(imp.names) == 1 and not imp.level and orig == imp.module:
                    table[alias] = _Target("file", c.file_ids[tpath], tpath)
                    continue
                if orig in c.top_level[tpath]:
                    table[alias] = _Target("symbol", c.top_level[tpath][orig], tpath)
                    continue
                # from pkg import submodule
                sub = self._resolve_python_module(f"{imp.module}.{orig}" if imp.module else orig, rec.path, imp.level)
                if sub:
                    table[alias] = _Target("file", c.file_ids[sub], sub)
                    c.graph.add_edge(Edge(c.file_ids[rec.path], c.file_ids[sub], "IMPORTS", file_path=rec.path,
                                          line=imp.line, props={"module": f"{imp.module}.{orig}"}))
                elif imp.names and len(imp.names) == 1 and imp.module == "" and imp.level:
                    pass
            return
        if lang in {"javascript", "typescript", "tsx"}:
            tpath = targets[0]
            for orig, alias in imp.names:
                if orig == "*":
                    table[alias] = _Target("file", c.file_ids[tpath], tpath)
                elif orig == "default":
                    tl = c.top_level[tpath]
                    sid = tl.get(alias) or next((tl[e] for e in c.files[tpath].extraction.exports if e in tl), None)
                    table[alias] = _Target("symbol", sid, tpath) if sid else _Target("file", c.file_ids[tpath], tpath)
                elif orig in c.top_level[tpath]:
                    table[alias] = _Target("symbol", c.top_level[tpath][orig], tpath)
            return
        for tpath in targets:
            for orig, alias in imp.names:
                if orig in c.top_level[tpath]:
                    table[alias] = _Target("symbol", c.top_level[tpath][orig], tpath)
                elif orig == "*":
                    table[alias] = _Target("file", c.file_ids[tpath], tpath)
            if lang in {"go"} and imp.names:
                table[imp.names[0][1]] = _Target("file", c.file_ids[tpath], tpath)
            if imp.is_wildcard or lang in {"c", "cpp"}:
                for name, sid in c.top_level[tpath].items():
                    table.setdefault(name, _Target("symbol", sid, tpath))

    # ============================================================== name resolution
    def _lookup(self, path: str, expr: str) -> tuple[_Target | None, list[str], str]:
        """Resolve the longest prefix of ``expr`` bound in the file. Returns (target, rest, resolution)."""
        table = self.ctx.local[path]
        parts = expr.split(".")
        for i in range(len(parts), 0, -1):
            head = ".".join(parts[:i])
            if head in table:
                return table[head], parts[i:], "exact" if i == len(parts) else "qualified"
        return None, parts, "unresolved"

    def _member(self, class_id: str, name: str, depth: int = 0) -> str | None:
        c = self.ctx
        if name in c.members.get(class_id, {}):
            return c.members[class_id][name]
        if depth > 6:
            return None
        for base in c.bases.get(class_id, []):
            hit = self._member(base, name, depth + 1)
            if hit:
                return hit
        return None

    def _descend(self, target: _Target, rest: list[str]) -> str | None:
        c = self.ctx
        current: str | None = target.id
        cur_kind = target.kind
        cur_file = target.file
        for part in rest:
            if cur_kind == "file" and cur_file:
                nxt = c.top_level[cur_file].get(part)
                if nxt is None:
                    return None
                current, cur_kind = nxt, "symbol"
            elif cur_kind == "symbol" and current and c.sym_kind.get(current) in TYPE_KINDS:
                nxt = self._member(current, part)
                if nxt is None:
                    return None
                current = nxt
            else:
                return None
        return current

    def _resolve_type(self, path: str, type_name: str) -> str | None:
        tid, res = self._resolve_expr(path, type_name, None)
        if tid and res != "external" and self.ctx.sym_kind.get(tid) in TYPE_KINDS:
            return tid
        return None

    def _resolve_expr(self, path: str, expr: str, enclosing_class: str | None,
                      local_types: dict[str, str] | None = None) -> tuple[str | None, str]:
        c = self.ctx
        parts = expr.split(".")
        if parts[0] in {"self", "cls", "this"} and enclosing_class:
            if len(parts) == 2:
                hit = self._member(enclosing_class, parts[1])
                return (hit, "qualified") if hit else (None, "unresolved")
            # self.repo.save → use the statically inferred attribute type when available
            attr_type = c.attr_types.get(enclosing_class, {}).get(parts[1])
            if attr_type and len(parts) == 3:
                tid = self._resolve_type(path, attr_type)
                hit = self._member(tid, parts[2]) if tid else None
                if hit:
                    return hit, "qualified"
            return self._heuristic(parts[-1], methods_only=True)
        if local_types and len(parts) == 2 and parts[0] in local_types:
            tid = self._resolve_type(path, local_types[parts[0]])
            hit = self._member(tid, parts[1]) if tid else None
            if hit:
                return hit, "qualified"
        if len(parts) == 1 and enclosing_class and self.ctx.files[path].language not in {"python", "javascript", "typescript", "tsx"}:
            # Java/C#/C++/PHP/Go: unqualified calls inside a class body target its own members first
            hit = self._member(enclosing_class, parts[0])
            if hit:
                return hit, "qualified"
        if parts[0] == "super()" and enclosing_class and len(parts) == 2:
            for base in c.bases.get(enclosing_class, []):
                hit = self._member(base, parts[1])
                if hit:
                    return hit, "qualified"
            return None, "unresolved"
        target, rest, res = self._lookup(path, expr)
        if target is not None:
            if target.kind == "external":
                return target.id, "external"
            hit = self._descend(target, rest) if rest else target.id
            if hit:
                return hit, ("exact" if not rest and target.kind == "symbol" else "qualified")
            if rest:
                return self._heuristic(rest[-1], methods_only=True)
            return None, "unresolved"
        if len(parts) == 1:
            return self._heuristic(parts[0], methods_only=False)
        if parts[0] in {"?", ""}:
            return self._heuristic(parts[-1], methods_only=True)
        return self._heuristic(parts[-1], methods_only=True)

    def _heuristic(self, name: str, methods_only: bool) -> tuple[str | None, str]:
        c = self.ctx
        if name in COMMON_NOISE or len(name) < 3 or name.startswith("_") and name.startswith("__"):
            return None, "unresolved"
        cands = [s for s in c.by_name.get(name, []) if (not methods_only or c.sym_kind.get(s) == "Method")]
        if len(cands) == 1:
            return cands[0], "heuristic"
        return None, "unresolved"

    # ============================================================== inheritance
    def _inheritance(self) -> None:
        c, g = self.ctx, self.ctx.graph
        pending = []
        for path, rec in c.files.items():
            for inh in rec.extraction.inherits:
                child = c.sym_ids.get((path, inh.child))
                if not child:
                    continue
                pending.append((path, child, inh))
        for path, child, inh in pending:
            base = inh.base.split("[")[0].split("<")[0].strip()
            target, res = self._resolve_expr(path, base, None)
            if target and res != "external" and c.sym_kind.get(target) in TYPE_KINDS:
                c.bases[child].append(target)
                g.add_edge(Edge(child, target, inh.relation, file_path=path, line=inh.line, resolution=res))
            else:
                node = g.nodes.get(child)
                if node is not None:
                    node.props.setdefault("external_bases", []).append(base)
                    if res == "external" and target:
                        g.add_edge(Edge(child, target, "USES", file_path=path, line=inh.line, resolution="qualified",
                                        props={"via": "base_class", "base": base}))

    # ============================================================== calls & side effects
    def _calls_and_effects(self) -> None:
        c, g = self.ctx, self.ctx.graph
        for path, rec in c.files.items():
            fid = c.file_ids[path]
            sym_by_q = {s.qualified_name: s for s in rec.extraction.symbols}
            unresolved: dict[str, list[str]] = defaultdict(list)
            for call in rec.extraction.calls:
                caller_sym = sym_by_q.get(call.caller) if call.caller else None
                caller_id = caller_sym.meta.get("_id") if caller_sym else fid
                if caller_sym and caller_sym.qualified_name.startswith("route:"):
                    caller_id = caller_sym.meta.get("_endpoint_id", caller_id)
                enclosing_class = None
                if caller_sym is not None and caller_sym.parent:
                    pid = c.sym_ids.get((path, caller_sym.parent))
                    if pid and c.sym_kind.get(pid) in TYPE_KINDS:
                        enclosing_class = pid
                if call.callee.startswith("http:"):
                    self._link_url(caller_id, call.callee[5:], path, call.line)
                    continue
                local_types = caller_sym.meta.get("local_types") if caller_sym is not None else None
                target, res = self._resolve_expr(path, call.callee, enclosing_class, local_types)
                if target is None:
                    if call.callee not in COMMON_NOISE and caller_id != fid:
                        unresolved[caller_id].append(call.callee)
                    continue
                if res == "external":
                    g.add_edge(Edge(caller_id, target, "USES", file_path=path, line=call.line, resolution="qualified",
                                    props={"call": call.callee}))
                    continue
                kind = c.sym_kind.get(target)
                if caller_sym and caller_sym.qualified_name.startswith("route:") and kind in CALLABLE_KINDS:
                    g.add_edge(Edge(target, caller_id, "HANDLES", file_path=path, line=call.line, resolution=res, method="route_registration"))
                    continue
                if target == caller_id:
                    g.add_edge(Edge(caller_id, target, "CALLS", file_path=path, line=call.line, resolution=res, props={"recursive": True}))
                    continue
                g.add_edge(Edge(caller_id, target, "CALLS", file_path=path, line=call.line, resolution=res,
                                props={"instantiation": True} if kind in TYPE_KINDS else {}))
                target_node = g.nodes.get(target)
                if caller_sym is not None and caller_sym.kind == "test" and target_node is not None and target_node.file_path != path:
                    g.add_edge(Edge(caller_id, target, "TESTS", file_path=path, line=call.line, resolution=res))
            for cid, names in unresolved.items():
                node = g.nodes.get(cid)
                if node is not None:
                    node.props["unresolved_calls"] = sorted(set(names))[:30]
            # db + external effects
            for sym in rec.extraction.symbols:
                sid = sym.meta.get("_id")
                if not sid:
                    continue
                for acc in sym.meta.get("db_access", []) or []:
                    etype = "READS_FROM" if acc["op"] == "read" else "WRITES_TO"
                    hit = False
                    for model in acc.get("models", []) or []:
                        tgt, res = self._resolve_expr(path, model, None)
                        if tgt and c.sym_kind.get(tgt) == "DatabaseModel":
                            g.add_edge(Edge(sid, tgt, etype, file_path=path, line=acc["line"], resolution=res,
                                            method="static_db_pattern", props={"call": acc.get("call")}))
                            hit = True
                    for table in acc.get("tables", []) or []:
                        g.add_edge(Edge(sid, self._table(table), etype, file_path=path, line=acc["line"],
                                        method="sql_literal", props={"call": acc.get("call")}))
                        hit = True
                    if not hit:
                        node = g.nodes.get(sid)
                        if node is not None:
                            node.props.setdefault("db_operations", []).append(f"{acc['op']}:{acc.get('call')}")
                for ext in sym.meta.get("external_calls", []) or []:
                    node = g.nodes.get(sid)
                    if node is not None:
                        node.props.setdefault("external_calls", []).append(ext.get("call"))
                    if ext.get("url"):
                        self._link_url(sid, ext["url"], path, ext.get("line"))

    def _link_url(self, caller_id: str, url: str, path: str, line: int | None) -> None:
        c = self.ctx
        m = re.match(r"^(?:https?://[^/]+)?(/[^?#]*)", url)
        if not m:
            return
        u = m.group(1).rstrip("/") or "/"
        matches = [eid for route, rx, eid in c.endpoint_routes if rx.match(u)]
        if not matches:
            # allow API prefixes such as /api mounted at router level
            matches = [eid for route, rx, eid in c.endpoint_routes if route != "/" and u.endswith(route.rstrip("/"))]
        for eid in matches[:3]:
            c.graph.add_edge(Edge(caller_id, eid, "REFERENCES", file_path=path, line=line, resolution="heuristic",
                                  method="url_match", props={"url": url}))

    def _tests_by_convention(self) -> None:
        c, g = self.ctx, self.ctx.graph
        stems: dict[str, list[str]] = defaultdict(list)
        for path in c.files:
            stem = PurePosixPath(path).stem
            stems[stem].append(path)
        for path in c.files:
            name = PurePosixPath(path)
            stem = name.stem
            subject = None
            for pat in (r"^test_(.+)$", r"^(.+)_test$", r"^(.+)\.(test|spec)$", r"^(.+)Test$", r"^(.+)Tests$"):
                m = re.match(pat, stem)
                if m:
                    subject = m.group(1)
                    break
            if not subject:
                continue
            for target in stems.get(subject, []):
                if target != path:
                    g.add_edge(Edge(c.file_ids[path], c.file_ids[target], "TESTS", file_path=path, resolution="heuristic",
                                    method="naming_convention"))

    def _module_dependencies(self) -> None:
        c, g = self.ctx, self.ctx.graph
        weights: dict[tuple[str, str], int] = defaultdict(int)
        for (src, etype, tgt), edge in list(g.edges.items()):
            if etype != "IMPORTS":
                continue
            s, t = g.nodes.get(src), g.nodes.get(tgt)
            if not s or not t or s.kind != "File" or t.kind != "File":
                continue
            sd, td = posixpath.dirname(s.file_path or ""), posixpath.dirname(t.file_path or "")
            if sd == td:
                continue
            sm, tm = c.nid("Module", sd or "."), c.nid("Module", td or ".")
            if sm in g.nodes and tm in g.nodes:
                weights[(sm, tm)] += 1
        for (sm, tm), w in weights.items():
            g.add_edge(Edge(sm, tm, "DEPENDS_ON", method="aggregated_imports", props={"weight": w}))


def build_graph(repo_id: str, repo_name: str, records: list[FileRecord]) -> GraphData:
    return GraphBuilder(repo_id, repo_name, records).build()
