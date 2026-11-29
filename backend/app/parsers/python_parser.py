"""Python extraction using the standard library ``ast`` (precise, deterministic)."""
from __future__ import annotations

import ast
import re

from app.parsers.base import CallRef, ExtractedSymbol, FileExtraction, ImportRef, InheritanceRef

HTTP_METHODS = {"get", "post", "put", "patch", "delete", "head", "options", "route", "api_route", "websocket"}
DB_MODEL_BASES = re.compile(r"(^|\.)(Model|Base|DeclarativeBase|SQLModel|Document)$")
STRONG_DB_BASES = re.compile(r"^(db\.Model|models\.Model|DeclarativeBase|orm\.DeclarativeBase|SQLModel|mongoengine\.Document)$")
SCHEMA_BASES = re.compile(r"(^|\.)(BaseModel|Schema|TypedDict|Serializer|ModelSerializer)$")
DB_READ_ATTRS = {"query", "get", "filter", "filter_by", "all", "first", "one", "scalars", "scalar",
                 "select", "find", "find_one", "fetchone", "fetchall", "objects", "exists", "count"}
DB_WRITE_ATTRS = {"add", "add_all", "commit", "delete", "merge", "save", "create", "update",
                  "insert", "insert_one", "update_one", "delete_one", "bulk_create", "flush"}
DB_RECEIVERS = re.compile(r"(^|\.)(db|session|sess|conn|connection|cursor|objects|collection|repo|repository)$", re.I)
HTTP_CLIENTS = re.compile(r"^(requests|httpx|aiohttp|urllib\.request|client|http_client|session)\.(get|post|put|patch|delete|request|urlopen|fetch)$")
SQL_TABLE = re.compile(r"\b(FROM|JOIN|INTO|UPDATE)\s+[`\"\[]?([A-Za-z_][\w.]*)", re.I)


def _unparse(node: ast.AST | None) -> str:
    if node is None:
        return ""
    try:
        return ast.unparse(node)
    except Exception:  # pragma: no cover
        return ""


def _clean_type(annotation: str | None) -> str | None:
    """'UserRepository | None' / 'Optional[UserRepository]' → 'UserRepository' (classes only)."""
    if not annotation:
        return None
    a = annotation.strip().strip("'\"")
    m = re.match(r"^(?:Optional|typing\.Optional)\[(.+)\]$", a)
    if m:
        a = m.group(1)
    parts = [p.strip() for p in a.split("|") if p.strip() not in {"None", ""}]
    if len(parts) != 1:
        return None
    a = parts[0]
    if not re.match(r"^[A-Za-z_][\w.]*$", a):
        return None
    if a.split(".")[-1][:1].isupper() and a not in {"Any", "Dict", "List", "Set", "Tuple", "Callable"}:
        return a
    return None


def _callee_name(func: ast.AST) -> str | None:
    if isinstance(func, ast.Name):
        return func.id
    if isinstance(func, ast.Attribute):
        base = _callee_name(func.value)
        if base is None:
            # e.g. foo().bar() → "?.bar"
            return f"?.{func.attr}"
        return f"{base}.{func.attr}"
    if isinstance(func, ast.Call):
        inner = _callee_name(func.func)
        return f"{inner}()" if inner else None
    if isinstance(func, ast.Subscript):
        inner = _callee_name(func.value)
        return f"{inner}[]" if inner else None
    return None


def _signature(fn: ast.FunctionDef | ast.AsyncFunctionDef) -> tuple[str, list[dict], str | None]:
    params: list[dict] = []
    a = fn.args
    defaults = [None] * (len(a.posonlyargs) + len(a.args) - len(a.defaults)) + list(a.defaults)
    for arg, default in zip([*a.posonlyargs, *a.args], defaults):
        params.append({"name": arg.arg, "type": _unparse(arg.annotation) or None,
                       "default": _unparse(default) if default is not None else None})
    if a.vararg:
        params.append({"name": "*" + a.vararg.arg, "type": _unparse(a.vararg.annotation) or None, "default": None})
    for arg, default in zip(a.kwonlyargs, a.kw_defaults):
        params.append({"name": arg.arg, "type": _unparse(arg.annotation) or None,
                       "default": _unparse(default) if default is not None else None})
    if a.kwarg:
        params.append({"name": "**" + a.kwarg.arg, "type": _unparse(a.kwarg.annotation) or None, "default": None})
    returns = _unparse(fn.returns) or None
    prefix = "async def" if isinstance(fn, ast.AsyncFunctionDef) else "def"
    rendered = ", ".join(
        p["name"] + (f": {p['type']}" if p["type"] else "") + (f" = {p['default']}" if p["default"] else "")
        for p in params
    )
    sig = f"{prefix} {fn.name}({rendered})" + (f" -> {returns}" if returns else "")
    return sig, params, returns


def _endpoint_from_decorators(decorators: list[ast.expr]) -> dict | None:
    for dec in decorators:
        if not isinstance(dec, ast.Call):
            continue
        name = _callee_name(dec.func) or ""
        parts = name.split(".")
        if len(parts) < 2 or parts[-1].lower() not in HTTP_METHODS:
            continue
        path = None
        if dec.args and isinstance(dec.args[0], ast.Constant) and isinstance(dec.args[0].value, str):
            path = dec.args[0].value
        for kw in dec.keywords:
            if kw.arg in {"path", "rule"} and isinstance(kw.value, ast.Constant):
                path = kw.value.value
        if path is None:
            continue
        methods = [parts[-1].upper()]
        if parts[-1].lower() in {"route", "api_route"}:
            methods = ["GET"]
            for kw in dec.keywords:
                if kw.arg == "methods" and isinstance(kw.value, (ast.List, ast.Tuple)):
                    methods = [str(e.value).upper() for e in kw.value.elts if isinstance(e, ast.Constant)]
        return {"http_methods": methods, "route": path, "router": ".".join(parts[:-1]), "framework": "python"}
    return None


class _Visitor(ast.NodeVisitor):
    def __init__(self, out: FileExtraction, is_test_file: bool):
        self.out = out
        self.scope: list[tuple[str, str]] = []  # (qualified name, kind)
        self.is_test_file = is_test_file
        self._sym_index: dict[str, ExtractedSymbol] = {}

    def _record_types(self, node: ast.Assign) -> None:
        """Lightweight static typing: ``x = ClassName(...)``, ``self.attr = typed_param``."""
        fn_q = self._current_function()
        fn = self._sym_index.get(fn_q) if fn_q else None
        if fn is None or len(node.targets) != 1:
            return
        target, value = node.targets[0], node.value
        inferred = None
        if isinstance(value, ast.Call):
            callee = _callee_name(value.func) or ""
            if callee.split(".")[-1][:1].isupper():
                inferred = callee
        elif isinstance(value, ast.Name):
            inferred = fn.meta.get("local_types", {}).get(value.id)
        if not inferred:
            return
        if isinstance(target, ast.Name):
            fn.meta.setdefault("local_types", {})[target.id] = inferred
        elif isinstance(target, ast.Attribute) and isinstance(target.value, ast.Name) and target.value.id == "self":
            cls = self._sym_index.get(fn.parent) if fn.parent else None
            if cls is not None:
                cls.meta.setdefault("attr_types", {})[target.attr] = inferred

    # -------------------------------------------------- helpers
    @property
    def current(self) -> str | None:
        return self.scope[-1][0] if self.scope else None

    def _qual(self, name: str) -> str:
        return f"{self.current}.{name}" if self.current else name

    def _in_class(self) -> bool:
        return bool(self.scope) and self.scope[-1][1] in {"class", "db_model", "schema", "test_class"}

    def _current_function(self) -> str | None:
        for q, kind in reversed(self.scope):
            if kind in {"function", "method", "endpoint", "test"}:
                return q
        return None

    # -------------------------------------------------- imports
    def visit_Import(self, node: ast.Import):
        for alias in node.names:
            self.out.imports.append(
                ImportRef(module=alias.name, names=[], line=node.lineno)
            )
            if alias.asname:
                self.out.imports[-1].names = [(alias.name, alias.asname)]

    def visit_ImportFrom(self, node: ast.ImportFrom):
        names = [(a.name, a.asname or a.name) for a in node.names]
        self.out.imports.append(
            ImportRef(module=node.module or "", names=[n for n in names if n[0] != "*"], line=node.lineno,
                      level=node.level, is_wildcard=any(n[0] == "*" for n in names))
        )

    # -------------------------------------------------- definitions
    def visit_ClassDef(self, node: ast.ClassDef):
        bases = [_unparse(b) for b in node.bases]
        qual = self._qual(node.name)
        kind = "class"
        meta: dict = {"bases": bases, "decorators": [_unparse(d) for d in node.decorator_list]}
        has_tablename = any(
            isinstance(s, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "__tablename__" for t in s.targets)
            for s in node.body
        )
        orm_fields = any(
            isinstance(s, (ast.Assign, ast.AnnAssign)) and isinstance(s.value, ast.Call)
            and (_callee_name(s.value.func) or "").split(".")[-1] in {"Column", "mapped_column", "relationship", "ForeignKey"}
            for s in node.body
        )
        strong_base = any(STRONG_DB_BASES.search(b) for b in bases)
        weak_base = any(DB_MODEL_BASES.search(b) for b in bases)
        if strong_base or has_tablename or (weak_base and orm_fields) or any("Entity" in d for d in meta["decorators"]):
            kind = "db_model"
            for stmt in node.body:
                if isinstance(stmt, ast.Assign) and any(
                    isinstance(t, ast.Name) and t.id == "__tablename__" for t in stmt.targets
                ) and isinstance(stmt.value, ast.Constant):
                    meta["table"] = stmt.value.value
                    self.out.tables.append((str(stmt.value.value), "define", stmt.lineno))
        elif any(SCHEMA_BASES.search(b) for b in bases):
            kind = "schema"
        elif node.name.startswith("Test") and self.is_test_file:
            kind = "test_class"
        fields = []
        for stmt in node.body:
            if isinstance(stmt, ast.AnnAssign) and isinstance(stmt.target, ast.Name):
                fields.append({"name": stmt.target.id, "type": _unparse(stmt.annotation)})
            elif isinstance(stmt, ast.Assign):
                for t in stmt.targets:
                    if isinstance(t, ast.Name) and not t.id.startswith("__"):
                        fields.append({"name": t.id, "type": None})
        meta["fields"] = fields[:50]
        sym = ExtractedSymbol(
            name=node.name, qualified_name=qual, kind=kind, start_line=node.lineno,
            end_line=node.end_lineno or node.lineno, signature=f"class {node.name}({', '.join(bases)})" if bases else f"class {node.name}",
            docstring=ast.get_docstring(node), parent=self.current, meta=meta,
        )
        self.out.symbols.append(sym)
        self._sym_index[qual] = sym
        for b in bases:
            if b and b not in {"object"}:
                self.out.inherits.append(InheritanceRef(child=qual, base=b, line=node.lineno))
        self.scope.append((qual, kind))
        self.generic_visit(node)
        self.scope.pop()

    def _visit_function(self, node: ast.FunctionDef | ast.AsyncFunctionDef):
        qual = self._qual(node.name)
        sig, params, returns = _signature(node)
        decorators = [_unparse(d) for d in node.decorator_list]
        kind = "method" if self._in_class() else "function"
        meta: dict = {"params": params, "returns": returns, "decorators": decorators,
                      "is_async": isinstance(node, ast.AsyncFunctionDef)}
        if kind == "method":
            meta["is_constructor"] = node.name == "__init__"
            meta["is_property"] = any(d in {"property", "cached_property"} or d.endswith(".setter") for d in decorators)
        endpoint = _endpoint_from_decorators(node.decorator_list)
        if endpoint:
            meta.update(endpoint)
            kind = "endpoint"
        elif node.name.startswith("test") and (self.is_test_file or (self.scope and self.scope[-1][1] == "test_class")):
            kind = "test"
        elif any(d.split("(")[0].split(".")[-1] in {"on", "on_event", "listener", "receiver", "subscribe", "event_handler", "handler"} for d in decorators):
            meta["event_handler"] = True
        local_types = {p["name"]: _clean_type(p["type"]) for p in params if p["type"] and _clean_type(p["type"])}
        if local_types:
            meta["local_types"] = local_types
        sym = ExtractedSymbol(
            name=node.name, qualified_name=qual, kind=kind, start_line=node.lineno,
            end_line=node.end_lineno or node.lineno, signature=sig, docstring=ast.get_docstring(node),
            parent=self.current, meta=meta,
        )
        self.out.symbols.append(sym)
        self._sym_index[qual] = sym
        self.scope.append((qual, kind))
        for d in node.decorator_list:  # decorators are evaluated in enclosing scope but belong to fn
            self.visit(d)
        for stmt in node.body:
            self.visit(stmt)
        self.scope.pop()

    visit_FunctionDef = _visit_function
    visit_AsyncFunctionDef = _visit_function

    # -------------------------------------------------- module-level variables
    def visit_Assign(self, node: ast.Assign):
        if self.scope:
            self._record_types(node)
        if not self.scope:
            for t in node.targets:
                if isinstance(t, ast.Name):
                    if t.id == "__all__" and isinstance(node.value, (ast.List, ast.Tuple)):
                        self.out.exports.extend(
                            str(e.value) for e in node.value.elts if isinstance(e, ast.Constant)
                        )
                    elif t.id.isupper() or t.id[0].isalpha():
                        # never keep literal values in the signature (could be credentials)
                        if isinstance(node.value, ast.Constant):
                            value = type(node.value.value).__name__
                        else:
                            value = _unparse(node.value)[:80]
                        kind = "config" if t.id.isupper() else "variable"
                        self.out.symbols.append(ExtractedSymbol(
                            name=t.id, qualified_name=t.id, kind=kind, start_line=node.lineno,
                            end_line=node.end_lineno or node.lineno, signature=f"{t.id} = {value}",
                        ))
        self.generic_visit(node)

    def visit_AnnAssign(self, node: ast.AnnAssign):
        if not self.scope and isinstance(node.target, ast.Name):
            self.out.symbols.append(ExtractedSymbol(
                name=node.target.id, qualified_name=node.target.id, kind="variable",
                start_line=node.lineno, end_line=node.end_lineno or node.lineno,
                signature=f"{node.target.id}: {_unparse(node.annotation)}",
            ))
        self.generic_visit(node)

    # -------------------------------------------------- expressions
    def visit_Call(self, node: ast.Call):
        name = _callee_name(node.func)
        caller = self._current_function()
        if name:
            self.out.calls.append(CallRef(caller=caller, callee=name, line=node.lineno))
            self._env_var(node, name)
            self._side_effects(node, name, caller)
        self.generic_visit(node)

    def visit_Subscript(self, node: ast.Subscript):
        # os.environ["NAME"]
        if _unparse(node.value) == "os.environ" and isinstance(node.slice, ast.Constant):
            self.out.env_vars.append((str(node.slice.value), node.lineno))
        self.generic_visit(node)

    def _env_var(self, node: ast.Call, name: str):
        if name in {"os.getenv", "os.environ.get", "getenv", "environ.get"} and node.args:
            arg = node.args[0]
            if isinstance(arg, ast.Constant) and isinstance(arg.value, str):
                self.out.env_vars.append((arg.value, node.lineno))

    def _side_effects(self, node: ast.Call, name: str, caller: str | None):
        if caller is None:
            return
        sym = next((s for s in reversed(self.out.symbols) if s.qualified_name == caller), None)
        if sym is None:
            return
        parts = name.split(".")
        attr = parts[-1]
        receiver = ".".join(parts[:-1])
        models = [a.id for a in node.args if isinstance(a, ast.Name) and a.id[:1].isupper()]
        if receiver and (DB_RECEIVERS.search(receiver) or receiver.endswith("objects")):
            if attr in DB_READ_ATTRS:
                sym.meta.setdefault("db_access", []).append({"op": "read", "line": node.lineno, "call": name, "models": models})
            elif attr in DB_WRITE_ATTRS:
                sym.meta.setdefault("db_access", []).append({"op": "write", "line": node.lineno, "call": name, "models": models})
        if parts[0][:1].isupper() and len(parts) >= 2 and parts[1] in {"query", "objects"}:
            sym.meta.setdefault("db_access", []).append({"op": "read", "line": node.lineno, "call": name, "models": [parts[0]]})
        if HTTP_CLIENTS.match(name):
            url = node.args[0].value if node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str) else None
            sym.meta.setdefault("external_calls", []).append({"call": name, "line": node.lineno, "url": url})
        if attr in {"execute", "executemany", "text"} and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str):
            sql = node.args[0].value
            for kw, table in SQL_TABLE.findall(sql):
                op = "read" if kw.upper() in {"FROM", "JOIN"} else "write"
                self.out.tables.append((table, op, node.lineno))
                sym.meta.setdefault("db_access", []).append({"op": op, "line": node.lineno, "call": name, "tables": [table]})


def parse_python(source: str, path: str) -> FileExtraction:
    out = FileExtraction(language="python")
    try:
        tree = ast.parse(source, filename=path)
    except SyntaxError as exc:
        out.errors.append(f"SyntaxError: {exc.msg} (line {exc.lineno})")
        return out
    out.module_doc = ast.get_docstring(tree)
    lower = path.lower()
    is_test = "/tests/" in f"/{lower}" or lower.rsplit("/", 1)[-1].startswith("test_") or lower.endswith("_test.py")
    _Visitor(out, is_test).visit(tree)
    return out
