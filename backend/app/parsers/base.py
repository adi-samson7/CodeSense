"""Language-neutral extraction results produced by every parser."""
from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass
class ExtractedSymbol:
    name: str
    qualified_name: str  # within the file, e.g. "UserService.login"
    kind: str  # module|class|interface|function|method|endpoint|db_model|schema|test|variable|table|config
    start_line: int
    end_line: int
    signature: str | None = None
    docstring: str | None = None
    parent: str | None = None  # qualified name of enclosing symbol
    meta: dict[str, Any] = field(default_factory=dict)


@dataclass
class ImportRef:
    module: str  # as written: "app.services.auth", "./utils", "java.util.List"
    names: list[tuple[str, str]] = field(default_factory=list)  # (imported name, local alias)
    line: int = 0
    level: int = 0  # python relative import level
    is_wildcard: bool = False


@dataclass
class CallRef:
    caller: str | None  # qualified name of enclosing function/method (None = module level)
    callee: str  # raw callee expression text, e.g. "self.repo.save", "validate_token"
    line: int


@dataclass
class InheritanceRef:
    child: str  # qualified name
    base: str  # raw base expression
    relation: str = "EXTENDS"  # EXTENDS | IMPLEMENTS
    line: int = 0


@dataclass
class FileExtraction:
    language: str
    module_doc: str | None = None
    symbols: list[ExtractedSymbol] = field(default_factory=list)
    imports: list[ImportRef] = field(default_factory=list)
    calls: list[CallRef] = field(default_factory=list)
    inherits: list[InheritanceRef] = field(default_factory=list)
    exports: list[str] = field(default_factory=list)
    env_vars: list[tuple[str, int]] = field(default_factory=list)  # names only, never values
    tables: list[tuple[str, str, int]] = field(default_factory=list)  # (table, op read|write|define, line)
    errors: list[str] = field(default_factory=list)
    partial: bool = False  # parser recovered from syntax errors

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> FileExtraction:
        return cls(
            language=d.get("language", "unknown"),
            module_doc=d.get("module_doc"),
            symbols=[ExtractedSymbol(**s) for s in d.get("symbols", [])],
            imports=[ImportRef(module=i["module"], names=[tuple(n) for n in i.get("names", [])],
                               line=i.get("line", 0), level=i.get("level", 0),
                               is_wildcard=i.get("is_wildcard", False)) for i in d.get("imports", [])],
            calls=[CallRef(**c) for c in d.get("calls", [])],
            inherits=[InheritanceRef(**i) for i in d.get("inherits", [])],
            exports=list(d.get("exports", [])),
            env_vars=[tuple(e) for e in d.get("env_vars", [])],
            tables=[tuple(t) for t in d.get("tables", [])],
            errors=list(d.get("errors", [])),
            partial=d.get("partial", False),
        )
