"""Tree-sitter based structural extraction for non-Python languages.

Extracts definitions (functions, methods, classes, interfaces, structs, traits), imports,
call sites, inheritance and well-known framework annotations (Express/Spring/ASP.NET routes,
JPA entities). There is no type inference: calls are recorded as written and resolved later
with explicit confidence levels.
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from functools import lru_cache

from app.parsers.base import CallRef, ExtractedSymbol, FileExtraction, ImportRef, InheritanceRef

log = logging.getLogger(__name__)


@dataclass
class LangSpec:
    functions: set[str] = field(default_factory=set)
    classes: set[str] = field(default_factory=set)
    interfaces: set[str] = field(default_factory=set)
    calls: set[str] = field(default_factory=set)
    imports: set[str] = field(default_factory=set)
    comment: set[str] = field(default_factory=lambda: {"comment"})


JS_LIKE = LangSpec(
    functions={"function_declaration", "generator_function_declaration", "method_definition",
               "function_signature"},
    classes={"class_declaration", "abstract_class_declaration", "class"},
    interfaces={"interface_declaration"},
    calls={"call_expression", "new_expression"},
    imports={"import_statement"},
)
SPECS: dict[str, LangSpec] = {
    "javascript": JS_LIKE,
    "typescript": JS_LIKE,
    "tsx": JS_LIKE,
    "java": LangSpec(
        functions={"method_declaration", "constructor_declaration"},
        classes={"class_declaration", "enum_declaration", "record_declaration"},
        interfaces={"interface_declaration", "annotation_type_declaration"},
        calls={"method_invocation", "object_creation_expression"},
        imports={"import_declaration"},
    ),
    "go": LangSpec(
        functions={"function_declaration", "method_declaration"},
        classes={"type_spec"},
        calls={"call_expression"},
        imports={"import_spec"},
    ),
    "rust": LangSpec(
        functions={"function_item", "function_signature_item"},
        classes={"struct_item", "enum_item", "impl_item"},
        interfaces={"trait_item"},
        calls={"call_expression", "macro_invocation"},
        imports={"use_declaration"},
        comment={"line_comment", "block_comment"},
    ),
    "c": LangSpec(
        functions={"function_definition"},
        classes={"struct_specifier"},
        calls={"call_expression"},
        imports={"preproc_include"},
    ),
    "cpp": LangSpec(
        functions={"function_definition"},
        classes={"class_specifier", "struct_specifier"},
        calls={"call_expression"},
        imports={"preproc_include"},
    ),
    "csharp": LangSpec(
        functions={"method_declaration", "constructor_declaration", "local_function_statement"},
        classes={"class_declaration", "struct_declaration", "record_declaration", "enum_declaration"},
        interfaces={"interface_declaration"},
        calls={"invocation_expression", "object_creation_expression"},
        imports={"using_directive"},
    ),
    "php": LangSpec(
        functions={"function_definition", "method_declaration"},
        classes={"class_declaration", "trait_declaration", "enum_declaration"},
        interfaces={"interface_declaration"},
        calls={"function_call_expression", "member_call_expression", "scoped_call_expression",
               "object_creation_expression"},
        imports={"namespace_use_declaration"},
    ),
    "ruby": LangSpec(
        functions={"method", "singleton_method"},
        classes={"class", "module"},
        calls={"call"},
        imports=set(),
    ),
}
GRAMMAR_NAMES = {"tsx": "tsx", "typescript": "typescript", "csharp": "csharp", "cpp": "cpp"}

HTTP_VERBS = {"get", "post", "put", "patch", "delete", "all", "use", "head", "options"}
SPRING_MAPPINGS = {"GetMapping": "GET", "PostMapping": "POST", "PutMapping": "PUT",
                   "DeleteMapping": "DELETE", "PatchMapping": "PATCH", "RequestMapping": "ANY"}
ASPNET_ATTRS = {"HttpGet": "GET", "HttpPost": "POST", "HttpPut": "PUT", "HttpDelete": "DELETE",
                "HttpPatch": "PATCH", "Route": "ANY"}
STRING_LIT = re.compile(r"""^[`"'](.*)[`"']$""", re.S)
ENV_PATTERNS = [
    re.compile(r"process\.env\.([A-Z_][A-Z0-9_]*)"),
    re.compile(r"process\.env\[\s*[\"']([A-Za-z_][\w]*)[\"']\s*\]"),
    re.compile(r"import\.meta\.env\.([A-Z_][A-Z0-9_]*)"),
    re.compile(r"System\.getenv\(\s*\"([\w]+)\"\s*\)"),
    re.compile(r"os\.Getenv\(\s*\"([\w]+)\"\s*\)"),
    re.compile(r"env::var\(\s*\"([\w]+)\"\s*\)"),
    re.compile(r"getenv\(\s*[\"']([\w]+)[\"']\s*\)"),
    re.compile(r"Environment\.GetEnvironmentVariable\(\s*\"([\w]+)\"\s*\)"),
    re.compile(r"ENV\[\s*[\"']([\w]+)[\"']\s*\]"),
    re.compile(r"\$_ENV\[\s*[\"']([\w]+)[\"']\s*\]"),
]
DB_HINTS = re.compile(r"\b(findAll|findOne|findById|findMany|findUnique|find|select|query|where|aggregate|"
                      r"save|insert|insertOne|insertMany|update|updateOne|updateMany|delete|deleteOne|"
                      r"deleteMany|create|upsert|destroy|persist|merge|executeQuery|executeUpdate)$")
DB_WRITE = {"save", "insert", "insertOne", "insertMany", "update", "updateOne", "updateMany", "delete",
            "deleteOne", "deleteMany", "create", "upsert", "destroy", "persist", "merge", "executeUpdate"}
HTTP_CLIENT_CALL = re.compile(r"^(fetch|axios(\.\w+)?|http\.(Get|Post|NewRequest)|\w*[Cc]lient\.(get|post|put|delete|patch|send)|HttpClient\.\w+|restTemplate\.\w+|requests?\.\w+)$")


@lru_cache(maxsize=32)
def _parser(lang: str):
    from tree_sitter_language_pack import get_parser  # type: ignore

    return get_parser(GRAMMAR_NAMES.get(lang, lang))


def available(lang: str) -> bool:
    if lang not in SPECS:
        return False
    try:
        _parser(lang)
        return True
    except Exception as exc:  # pragma: no cover - depends on installed grammars
        log.warning("tree-sitter grammar unavailable for %s: %s", lang, exc)
        return False


class _Extractor:
    def __init__(self, lang: str, src: bytes, path: str):
        self.lang = lang
        self.spec = SPECS[lang]
        self.src = src
        self.path = path
        self.out = FileExtraction(language=lang)
        self.scope: list[tuple[str, str]] = []
        lower = path.lower()
        self.is_test_file = bool(re.search(r"(^|/)(tests?|__tests__|spec)/|[._-](test|spec)\.\w+$|Test\.\w+$|_test\.go$", lower if lang != "java" else path))

    # ------------------------------------------------------------ utils
    def text(self, node) -> str:
        if node is None:
            return ""
        return self.src[node.start_byte : node.end_byte].decode("utf-8", errors="replace")

    @staticmethod
    def line(node) -> int:
        return node.start_point[0] + 1

    @staticmethod
    def end_line(node) -> int:
        return node.end_point[0] + 1

    def field(self, node, name: str):
        try:
            return node.child_by_field_name(name)
        except Exception:  # pragma: no cover
            return None

    def qual(self, name: str) -> str:
        return f"{self.scope[-1][0]}.{name}" if self.scope else name

    def current_function(self) -> str | None:
        for q, kind in reversed(self.scope):
            if kind in {"function", "method", "endpoint", "test"}:
                return q
        return None

    def in_class(self) -> bool:
        return bool(self.scope) and self.scope[-1][1] in {"class", "interface", "db_model", "struct"}

    def doc_before(self, node) -> str | None:
        prev = node.prev_named_sibling
        lines: list[str] = []
        while prev is not None and prev.type in self.spec.comment and self.end_line(prev) >= self.line(node) - 1 - len(lines):
            lines.insert(0, self.text(prev))
            node = prev
            prev = prev.prev_named_sibling
        if not lines:
            return None
        cleaned = re.sub(r"^\s*(/\*\*?|\*/|\*|//+|#)\s?", "", "\n".join(lines), flags=re.M)
        return cleaned.strip()[:2000] or None

    # ------------------------------------------------------------ names
    def def_name(self, node) -> str | None:
        n = self.field(node, "name")
        if n is not None:
            return self.text(n)
        if self.lang in {"c", "cpp"} and node.type == "function_definition":
            d = self.field(node, "declarator")
            while d is not None and d.type not in {"identifier", "field_identifier", "qualified_identifier",
                                                    "destructor_name", "operator_name"}:
                d = self.field(d, "declarator") or (d.named_children[0] if d.named_children else None)
            return self.text(d) if d is not None else None
        if self.lang == "rust" and node.type == "impl_item":
            t = self.field(node, "type")
            return self.text(t) if t is not None else None
        if self.lang == "go" and node.type == "type_spec":
            return self.text(self.field(node, "name"))
        return None

    # ------------------------------------------------------------ walk
    def walk(self, node) -> None:
        t = node.type
        spec = self.spec
        if t in spec.imports:
            self.handle_import(node)
        if self.lang in {"javascript", "typescript", "tsx"} and t == "variable_declarator":
            value = self.field(node, "value")
            if value is not None and value.type in {"arrow_function", "function_expression", "function"}:
                name = self.text(self.field(node, "name"))
                if name:
                    self.handle_function(value, name, outer=node.parent.parent if node.parent else node)
                    return
        if self.lang in {"javascript", "typescript", "tsx"} and t == "export_statement":
            self.handle_export(node)
        if t in spec.calls:
            self.handle_call(node)
        if t in spec.classes or t in spec.interfaces:
            if self.handle_class(node):
                return
        if t in spec.functions:
            name = self.def_name(node)
            if name:
                self.handle_function(node, name)
                return
        for child in node.named_children:
            self.walk(child)

    # ------------------------------------------------------------ handlers
    def handle_class(self, node) -> bool:
        name = self.def_name(node)
        if not name:
            return False
        t = node.type
        if self.lang == "go":
            ty = self.field(node, "type")
            if ty is None or ty.type not in {"struct_type", "interface_type"}:
                return False
            kind = "interface" if ty.type == "interface_type" else "class"
        elif self.lang == "rust" and t == "impl_item":
            # methods of an impl block belong to the type; trait impl → IMPLEMENTS
            trait = self.field(node, "trait")
            qual = name
            if trait is not None:
                self.out.inherits.append(InheritanceRef(child=name, base=self.text(trait), relation="IMPLEMENTS", line=self.line(node)))
            self.scope.append((qual, "class"))
            for c in node.named_children:
                self.walk(c)
            self.scope.pop()
            return True
        else:
            kind = "interface" if t in self.spec.interfaces else "class"
        if self.lang == "ruby" and t == "module":
            kind = "module"
        qual = self.qual(name)
        annotations = self.annotations(node)
        meta: dict = {"annotations": annotations, "node_type": t}
        if any(a in {"Entity", "Table", "Document"} for a in annotations) or re.search(r"(extends|<)\s*(Model|ApplicationRecord|ActiveRecord::Base|Eloquent)\b", self.text(node)[:300]):
            kind = "db_model"
        if self.lang == "typescript" or self.lang == "tsx":
            head = self.text(node)[:300]
            if "@Entity" in head:
                kind = "db_model"
        bases = self.bases(node)
        for rel, base in bases:
            self.out.inherits.append(InheritanceRef(child=qual, base=base, relation=rel, line=self.line(node)))
        meta["bases"] = [b for _, b in bases]
        header = self.text(node).split("{", 1)[0].strip().splitlines()[0][:200] if self.text(node) else name
        self.out.symbols.append(ExtractedSymbol(
            name=name, qualified_name=qual, kind=kind, start_line=self.line(node), end_line=self.end_line(node),
            signature=header, docstring=self.doc_before(node), parent=self.scope[-1][0] if self.scope else None, meta=meta,
        ))
        self.scope.append((qual, "class" if kind != "interface" else "interface"))
        body = self.field(node, "body")
        for c in (body.named_children if body is not None else node.named_children):
            self.walk(c)
        self.scope.pop()
        return True

    def handle_function(self, node, name: str, outer=None) -> None:
        anchor = outer or node
        kind = "method" if self.in_class() else "function"
        if self.lang == "go" and node.type == "method_declaration":
            recv = self.text(self.field(node, "receiver"))
            m = re.search(r"\*?\s*(\w+)\s*\)$", recv)
            recv_type = m.group(1) if m else None
            qual = f"{recv_type}.{name}" if recv_type else name
            kind = "method"
        else:
            qual = self.qual(name)
        params_node = self.field(node, "parameters") or self.field(node, "parameter_list")
        ret = self.field(node, "return_type") or self.field(node, "result") or self.field(node, "type")
        body_text = self.text(node)
        header = body_text.split("{", 1)[0].strip()
        header = " ".join(header.split())[:300]
        annotations = self.annotations(anchor)
        meta: dict = {"params": self.text(params_node)[:300] if params_node is not None else None,
                      "returns": self.text(ret)[:120] if ret is not None and ret is not params_node else None,
                      "annotations": annotations}
        if node.type in {"constructor_declaration"} or name in {"constructor", "__construct", "initialize"}:
            meta["is_constructor"] = True
        route = self.route_from_annotations(anchor)
        if route:
            meta.update(route)
            kind = "endpoint"
        elif self.is_test_file and (name.lower().startswith("test") or "Test" in annotations):
            kind = "test"
        self.out.symbols.append(ExtractedSymbol(
            name=name, qualified_name=qual, kind=kind, start_line=self.line(anchor), end_line=self.end_line(node),
            signature=header, docstring=self.doc_before(anchor), parent=self.scope[-1][0] if self.scope else None, meta=meta,
        ))
        self.scope.append((qual, kind))
        for c in node.named_children:
            self.walk(c)
        self.scope.pop()

    def handle_call(self, node) -> None:
        lang = self.lang
        callee = None
        if lang == "java" and node.type == "method_invocation":
            obj, name = self.field(node, "object"), self.field(node, "name")
            callee = (self.text(obj) + "." if obj is not None else "") + self.text(name)
        elif node.type in {"new_expression", "object_creation_expression"}:
            ctor = self.field(node, "constructor") or self.field(node, "type")
            if ctor is None and node.named_children:
                ctor = node.named_children[0]
            callee = self.text(ctor).split("<")[0].split("(")[0].strip()
        elif lang == "csharp" and node.type == "invocation_expression":
            callee = self.text(self.field(node, "function") or node.named_children[0])
        elif lang == "php":
            if node.type == "function_call_expression":
                callee = self.text(self.field(node, "function"))
            else:
                obj = self.field(node, "object") or self.field(node, "scope")
                callee = self.text(obj).lstrip("$") + "." + self.text(self.field(node, "name"))
        elif lang == "ruby":
            recv, meth = self.field(node, "receiver"), self.field(node, "method")
            callee = (self.text(recv) + "." if recv is not None else "") + self.text(meth)
            if self.text(meth) in {"require", "require_relative"}:
                args = self.field(node, "arguments")
                if args is not None:
                    m = STRING_LIT.match(self.text(args.named_children[0]) if args.named_children else "")
                    if m:
                        self.out.imports.append(ImportRef(module=("./" if self.text(meth) == "require_relative" else "") + m.group(1), line=self.line(node)))
        elif lang == "rust" and node.type == "macro_invocation":
            callee = self.text(self.field(node, "macro")) + "!"
        else:
            fn = self.field(node, "function")
            callee = self.text(fn) if fn is not None else None
        if not callee:
            return
        callee = re.sub(r"\s+", "", callee)
        callee = re.sub(r"\?\.", ".", callee)
        callee = re.sub(r"^(this|self|\$this)(\.|::|->)", "self.", callee).replace("->", ".").replace("::", ".")
        if len(callee) > 200:
            return
        caller = self.current_function()
        line = self.line(node)
        self.out.calls.append(CallRef(caller=caller, callee=callee, line=line))
        self.detect_route_call(node, callee)
        self.detect_side_effects(node, callee, caller, line)
        if callee == "require" and lang in {"javascript", "typescript", "tsx"}:
            args = self.field(node, "arguments")
            if args is not None and args.named_children:
                m = STRING_LIT.match(self.text(args.named_children[0]))
                if m:
                    self.out.imports.append(ImportRef(module=m.group(1), line=line))

    def handle_import(self, node) -> None:
        text = self.text(node)
        line = self.line(node)
        lang = self.lang
        if lang in {"javascript", "typescript", "tsx"}:
            src = self.field(node, "source")
            module = STRING_LIT.match(self.text(src)).group(1) if src is not None and STRING_LIT.match(self.text(src)) else None
            if module is None:
                return
            names: list[tuple[str, str]] = []
            m = re.search(r"\{([^}]*)\}", text)
            if m:
                for part in m.group(1).split(","):
                    part = part.strip().removeprefix("type ").strip()
                    if not part:
                        continue
                    bits = re.split(r"\s+as\s+", part)
                    names.append((bits[0].strip(), bits[-1].strip()))
            d = re.match(r"import\s+(?:type\s+)?([A-Za-z_$][\w$]*)\s*(,|from)", text)
            if d:
                names.append(("default", d.group(1)))
            ns = re.search(r"\*\s+as\s+([A-Za-z_$][\w$]*)", text)
            if ns:
                names.append(("*", ns.group(1)))
            self.out.imports.append(ImportRef(module=module, names=names, line=line))
        elif lang == "java":
            m = re.match(r"import\s+(static\s+)?([\w.]+?)(\.\*)?\s*;", text)
            if m:
                full = m.group(2)
                if m.group(3):
                    self.out.imports.append(ImportRef(module=full, line=line, is_wildcard=True))
                else:
                    mod, _, name = full.rpartition(".")
                    self.out.imports.append(ImportRef(module=mod, names=[(name, name)], line=line))
        elif lang == "go":
            path = self.field(node, "path")
            alias = self.field(node, "name")
            m = STRING_LIT.match(self.text(path)) if path is not None else None
            if m:
                mod = m.group(1)
                local = self.text(alias) if alias is not None else mod.rsplit("/", 1)[-1]
                self.out.imports.append(ImportRef(module=mod, names=[("*", local)], line=line))
        elif lang == "rust":
            body = text.removeprefix("pub ").removeprefix("use ").rstrip(";").strip()
            m = re.match(r"(.*)::\{(.*)\}$", body, re.S)
            if m:
                names = [(n.strip().split(" as ")[0], n.strip().split(" as ")[-1]) for n in m.group(2).split(",") if n.strip()]
                self.out.imports.append(ImportRef(module=m.group(1).replace("::", "."), names=names, line=line))
            else:
                mod, _, name = body.rpartition("::")
                self.out.imports.append(ImportRef(module=mod.replace("::", "."), names=[(name, name)] if name else [], line=line))
        elif lang in {"c", "cpp"}:
            m = re.search(r"#\s*include\s*[<\"]([^>\"]+)[>\"]", text)
            if m:
                self.out.imports.append(ImportRef(module=m.group(1), line=line, level=1 if '"' in text else 0))
        elif lang == "csharp":
            m = re.match(r"(?:global\s+)?using\s+(?:static\s+)?(?:(\w+)\s*=\s*)?([\w.]+)\s*;", text)
            if m:
                self.out.imports.append(ImportRef(module=m.group(2), names=[("*", m.group(1) or m.group(2))], line=line, is_wildcard=True))
        elif lang == "php":
            for m in re.finditer(r"([\w\\]+)(?:\s+as\s+(\w+))?", text.removeprefix("use").strip().rstrip(";")):
                full = m.group(1).strip("\\")
                if not full or full in {"function", "const"}:
                    continue
                mod, _, name = full.rpartition("\\")
                self.out.imports.append(ImportRef(module=mod.replace("\\", "."), names=[(name, m.group(2) or name)], line=line))

    def handle_export(self, node) -> None:
        text = self.text(node)
        for m in re.finditer(r"export\s+(?:default\s+)?(?:async\s+)?(?:function\*?|class|const|let|var|interface|type|enum)\s+([A-Za-z_$][\w$]*)", text[:400]):
            self.out.exports.append(m.group(1))
        m = re.match(r"export\s*\{([^}]*)\}", text)
        if m:
            self.out.exports.extend(p.strip().split(" as ")[-1] for p in m.group(1).split(",") if p.strip())

    # ------------------------------------------------------------ framework detection
    def annotations(self, node) -> list[str]:
        found: list[str] = []
        lang = self.lang
        if lang == "java":
            mods = next((c for c in node.named_children if c.type == "modifiers"), None)
            if mods is not None:
                found = [re.sub(r"^@", "", self.text(a)).split("(")[0] for a in mods.named_children
                         if a.type in {"marker_annotation", "annotation"}]
        elif lang == "csharp":
            for c in node.named_children:
                if c.type == "attribute_list":
                    found += [self.text(a).split("(")[0] for a in c.named_children if a.type == "attribute"]
        elif lang in {"typescript", "tsx", "javascript"}:
            prev = node.prev_named_sibling
            while prev is not None and prev.type == "decorator":
                found.insert(0, self.text(prev).lstrip("@").split("(")[0])
                prev = prev.prev_named_sibling
            for c in node.named_children:
                if c.type == "decorator":
                    found.append(self.text(c).lstrip("@").split("(")[0])
        return found

    def route_from_annotations(self, node) -> dict | None:
        text_head = self.text(node)[:600]
        lang = self.lang
        if lang == "java":
            for ann, verb in SPRING_MAPPINGS.items():
                m = re.search(rf"@{ann}\s*\(\s*(?:value\s*=\s*|path\s*=\s*)?\"([^\"]*)\"", text_head)
                if m or re.search(rf"@{ann}\b", text_head):
                    return {"http_methods": [verb], "route": m.group(1) if m else "", "framework": "spring"}
        if lang == "csharp":
            for ann, verb in ASPNET_ATTRS.items():
                m = re.search(rf"\[{ann}\s*(?:\(\s*\"([^\"]*)\"\s*\))?\]", text_head)
                if m:
                    return {"http_methods": [verb], "route": m.group(1) or "", "framework": "aspnet"}
        if lang in {"typescript", "tsx"}:
            for verb in ("Get", "Post", "Put", "Delete", "Patch"):
                anns = self.annotations(node)
                if verb in anns:
                    m = re.search(rf"@{verb}\(\s*['\"]([^'\"]*)['\"]", text_head)
                    return {"http_methods": [verb.upper()], "route": m.group(1) if m else "", "framework": "nestjs"}
        return None

    def detect_route_call(self, node, callee: str) -> None:
        """Express/Koa/Fastify style ``app.get('/path', handler)`` and Go ``http.HandleFunc``."""
        parts = callee.split(".")
        args = self.field(node, "arguments")
        if args is None or not args.named_children:
            return
        first = self.text(args.named_children[0])
        m = STRING_LIT.match(first)
        if not m:
            return
        route = m.group(1)
        verb = parts[-1]
        is_route = (
            (len(parts) == 2 and verb.lower() in HTTP_VERBS and route.startswith("/") and verb != "use")
            or (self.lang == "go" and verb in {"HandleFunc", "Handle", "GET", "POST", "PUT", "DELETE", "PATCH"} and route.startswith("/"))
            or (self.lang == "php" and parts[0] == "Route" and verb.lower() in HTTP_VERBS)
            or (self.lang == "ruby" and len(parts) == 1 and verb in {"get", "post", "put", "patch", "delete"} and route.startswith("/"))
        )
        if not is_route:
            return
        handler = None
        if len(args.named_children) > 1:
            last = args.named_children[-1]
            if last.type in {"identifier", "member_expression", "selector_expression", "field_expression", "scoped_identifier"}:
                handler = self.text(last).replace("this.", "self.")
        line = self.line(node)
        method = "ANY" if verb in {"HandleFunc", "Handle", "all"} else verb.upper()
        qual = f"{method} {route}"
        self.out.symbols.append(ExtractedSymbol(
            name=qual, qualified_name=f"route:{qual}:{line}", kind="endpoint", start_line=line,
            end_line=self.end_line(node), signature=" ".join(self.text(node).split())[:200],
            parent=self.scope[-1][0] if self.scope else None,
            meta={"http_methods": [method], "route": route, "router": ".".join(parts[:-1]), "handler": handler,
                  "framework": "express" if self.lang in {"javascript", "typescript", "tsx"} else self.lang},
        ))
        if handler:
            self.out.calls.append(CallRef(caller=f"route:{qual}:{line}", callee=handler, line=line))

    def detect_side_effects(self, node, callee: str, caller: str | None, line: int) -> None:
        if caller is None:
            return
        sym = next((s for s in reversed(self.out.symbols) if s.qualified_name == caller), None)
        if sym is None:
            return
        parts = callee.split(".")
        if len(parts) >= 2 and DB_HINTS.search(parts[-1]):
            receiver = parts[-2]
            if re.search(r"(repo|repository|model|db|prisma|knex|orm|session|collection|dao|entityManager|em|query)", receiver, re.I) or receiver[:1].isupper():
                sym.meta.setdefault("db_access", []).append({
                    "op": "write" if parts[-1] in DB_WRITE else "read", "line": line, "call": callee,
                    "models": [receiver] if receiver[:1].isupper() else [],
                })
        if HTTP_CLIENT_CALL.match(callee):
            url = None
            args = self.field(node, "arguments")
            if args is not None and args.named_children:
                first = self.text(args.named_children[0])
                m = STRING_LIT.match(first)
                if m:
                    url = m.group(1)
                elif args.named_children[0].type == "template_string":
                    url = re.sub(r"\$\{[^}]*\}", "{param}", first.strip("`"))
            sym.meta.setdefault("external_calls", []).append({"call": callee, "line": line, "url": url})

    def bases(self, node) -> list[tuple[str, str]]:
        out: list[tuple[str, str]] = []
        lang = self.lang
        text = self.text(node)
        head = text.split("{", 1)[0]
        if lang in {"javascript", "typescript", "tsx"}:
            m = re.search(r"\bextends\s+([\w$.]+)", head)
            if m:
                out.append(("EXTENDS", m.group(1)))
            m = re.search(r"\bimplements\s+([\w$.,\s<>]+)", head)
            if m:
                out += [("IMPLEMENTS", b.strip().split("<")[0]) for b in m.group(1).split(",") if b.strip()]
            if node.type == "interface_declaration":
                m = re.search(r"\bextends\s+([\w$.,\s<>]+)", head)
                if m:
                    out = [("EXTENDS", b.strip().split("<")[0]) for b in m.group(1).split(",") if b.strip()]
        elif lang == "java":
            m = re.search(r"\bextends\s+([\w.<>]+(?:\s*,\s*[\w.<>]+)*)", head)
            if m:
                out += [("EXTENDS", b.strip().split("<")[0]) for b in m.group(1).split(",")]
            m = re.search(r"\bimplements\s+([\w.,\s<>]+)", head)
            if m:
                out += [("IMPLEMENTS", b.strip().split("<")[0]) for b in m.group(1).split(",") if b.strip()]
        elif lang == "csharp":
            m = re.search(r":\s*([\w.,\s<>]+)$", head.strip())
            if m:
                for i, b in enumerate(x.strip().split("<")[0] for x in m.group(1).split(",") if x.strip()):
                    rel = "IMPLEMENTS" if (re.match(r"I[A-Z]", b.split(".")[-1]) or i > 0) else "EXTENDS"
                    out.append((rel, b))
        elif lang == "cpp":
            m = re.search(r":\s*((?:public|private|protected|virtual|\s|[\w:<>,])+)$", head.strip())
            if m:
                for b in m.group(1).split(","):
                    b = re.sub(r"\b(public|private|protected|virtual)\b", "", b).strip().split("<")[0]
                    if b:
                        out.append(("EXTENDS", b.replace("::", ".")))
        elif lang == "php":
            m = re.search(r"\bextends\s+([\w\\]+)", head)
            if m:
                out.append(("EXTENDS", m.group(1).split("\\")[-1]))
            m = re.search(r"\bimplements\s+([\w\\,\s]+)", head)
            if m:
                out += [("IMPLEMENTS", b.strip().split("\\")[-1]) for b in m.group(1).split(",") if b.strip()]
        elif lang == "ruby":
            sup = self.field(node, "superclass")
            if sup is not None:
                out.append(("EXTENDS", self.text(sup).lstrip("<").strip().replace("::", ".")))
        elif lang == "go":
            ty = self.field(node, "type")
            if ty is not None and ty.type == "struct_type":
                for fd in re.findall(r"^\s*\*?([A-Z]\w*)\s*$", self.text(ty), re.M):
                    out.append(("EXTENDS", fd))  # embedded struct
        return out

    def run(self) -> FileExtraction:
        tree = _parser(self.lang).parse(self.src)
        root = tree.root_node
        if root.has_error:
            self.out.partial = True
            self.out.errors.append("Syntax errors detected; extraction is best-effort")
        # leading file comment → module doc
        first = root.named_children[0] if root.named_children else None
        if first is not None and first.type in self.spec.comment:
            self.out.module_doc = re.sub(r"^\s*(/\*\*?|\*/|\*|//+|#)\s?", "", self.text(first), flags=re.M).strip()[:2000]
        self.walk(root)
        text = self.src.decode("utf-8", errors="replace")
        for pat in ENV_PATTERNS:
            for m in pat.finditer(text):
                self.out.env_vars.append((m.group(1), text.count("\n", 0, m.start()) + 1))
        return self.out


def parse_with_treesitter(source: str, path: str, lang: str) -> FileExtraction:
    return _Extractor(lang, source.encode("utf-8", errors="replace"), path).run()
