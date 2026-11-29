"""AST-aware chunking: one chunk per function/method/endpoint, a summary chunk per class,
a module chunk for file-level code, and section chunks for config/docs. Oversized symbols
are split into overlapping windows that repeat the signature line."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field

from app.ingestion.security import redact_secrets
from app.parsers.base import FileExtraction

CALLABLE = {"function", "method", "endpoint", "test"}
TYPES = {"class", "interface", "db_model", "schema", "test_class"}
SECTION = {"config", "doc_section", "table", "module"}


@dataclass
class Chunk:
    id: str
    file_path: str
    language: str | None
    symbol_name: str | None
    symbol_qualified: str | None
    symbol_type: str
    parent_symbol: str | None
    start_line: int
    end_line: int
    content: str
    related: list[str] = field(default_factory=list)
    symbol_id: str | None = None
    signature: str | None = None
    docstring: str | None = None

    def embedding_text(self) -> str:
        head = f"{self.file_path}"
        if self.symbol_qualified:
            head += f" :: {self.symbol_type} {self.symbol_qualified}"
        parts = [head]
        if self.docstring:
            parts.append(self.docstring[:500])
        parts.append(self.content)
        return "\n".join(parts)[:6000]


def _cid(repo_id: str, path: str, key: str, start: int) -> str:
    return hashlib.sha1(f"{repo_id}|{path}|{key}|{start}".encode()).hexdigest()[:32]


def _slice(lines: list[str], start: int, end: int) -> str:
    return "\n".join(lines[max(start - 1, 0) : end])


def build_chunks(repo_id: str, path: str, language: str | None, source: str, ex: FileExtraction,
                 symbol_ids: dict[str, str], max_lines: int = 120) -> list[Chunk]:
    lines = source.splitlines()
    total = len(lines)
    chunks: list[Chunk] = []
    covered = [False] * (total + 2)
    calls_by_caller: dict[str, list[str]] = {}
    for c in ex.calls:
        if c.caller:
            calls_by_caller.setdefault(c.caller, []).append(c.callee)

    def add(sym_q, sym_name, sym_type, parent, start, end, content, related=(), signature=None, doc=None):
        start = max(1, start)
        end = max(start, min(end, total or start))
        text, _ = redact_secrets(content)
        if not text.strip():
            return
        chunks.append(Chunk(
            id=_cid(repo_id, path, sym_q or sym_type, start), file_path=path, language=language,
            symbol_name=sym_name, symbol_qualified=sym_q, symbol_type=sym_type, parent_symbol=parent,
            start_line=start, end_line=end, content=text, related=list(dict.fromkeys(related))[:25],
            symbol_id=symbol_ids.get(sym_q) if sym_q else None, signature=signature, docstring=doc,
        ))

    symbols = [s for s in ex.symbols if s.start_line <= max(total, 1)]
    by_parent: dict[str, list] = {}
    for s in symbols:
        if s.parent:
            by_parent.setdefault(s.parent, []).append(s)

    for s in symbols:
        if s.kind in CALLABLE:
            span = s.end_line - s.start_line + 1
            related = calls_by_caller.get(s.qualified_name, [])
            if span <= max_lines:
                add(s.qualified_name, s.name, s.kind, s.parent, s.start_line, s.end_line,
                    _slice(lines, s.start_line, s.end_line), related, s.signature, s.docstring)
            else:
                step = max_lines - 15
                header = lines[s.start_line - 1] if s.start_line - 1 < total else ""
                for i, st in enumerate(range(s.start_line, s.end_line + 1, step)):
                    en = min(st + max_lines - 1, s.end_line)
                    body = _slice(lines, st, en)
                    if i > 0:
                        body = f"{header}\n    # … continued (part {i + 1})\n{body}"
                    add(f"{s.qualified_name}" if i == 0 else f"{s.qualified_name}#part{i + 1}", s.name, s.kind,
                        s.parent, st, en, body, related, s.signature, s.docstring)
                    if en >= s.end_line:
                        break
                # keep the symbol id on continuation chunks too
                for ch in chunks[-(i + 1):]:
                    ch.symbol_id = symbol_ids.get(s.qualified_name)
            for ln in range(s.start_line, min(s.end_line, total) + 1):
                covered[ln] = True
        elif s.kind in TYPES:
            members = sorted(by_parent.get(s.qualified_name, []), key=lambda m: m.start_line)
            first_member = next((m.start_line for m in members if m.kind in CALLABLE), None)
            head_end = (first_member - 1) if first_member else s.end_line
            head_end = min(head_end, s.start_line + max_lines - 1)
            content = _slice(lines, s.start_line, head_end)
            sigs = [f"  - {m.signature or m.name} (line {m.start_line})" for m in members if m.kind in CALLABLE]
            if sigs:
                content += "\n# members:\n" + "\n".join(sigs[:60])
            add(s.qualified_name, s.name, s.kind, s.parent, s.start_line, s.end_line, content,
                [m.name for m in members], s.signature, s.docstring)
            for ln in range(s.start_line, min(head_end, total) + 1):
                covered[ln] = True
        elif s.kind in SECTION:
            span = s.end_line - s.start_line + 1
            end = s.end_line if span <= max_lines else s.start_line + max_lines - 1
            add(s.qualified_name, s.name, s.kind, s.parent, s.start_line, end, _slice(lines, s.start_line, end),
                signature=s.signature, doc=s.docstring)
            for ln in range(s.start_line, min(s.end_line, total) + 1):
                covered[ln] = True

    # module-level remainder (imports, globals, top-level statements)
    remainder_runs: list[tuple[int, int]] = []
    run_start = None
    for ln in range(1, total + 1):
        if not covered[ln] and lines[ln - 1].strip():
            if run_start is None:
                run_start = ln
        elif run_start is not None and covered[ln]:
            remainder_runs.append((run_start, ln - 1))
            run_start = None
    if run_start is not None:
        remainder_runs.append((run_start, total))
    if remainder_runs:
        # merge into windows of at most max_lines
        window: list[tuple[int, int]] = []
        cur_start, cur_end = remainder_runs[0]
        for st, en in remainder_runs[1:]:
            if en - cur_start + 1 <= max_lines:
                cur_end = en
            else:
                window.append((cur_start, cur_end))
                cur_start, cur_end = st, en
        window.append((cur_start, cur_end))
        for idx, (st, en) in enumerate(window):
            body = "\n".join(lines[i - 1] for i in range(st, min(en, st + max_lines - 1) + 1) if not covered[i])
            if len(body.strip()) < 15:
                continue
            add(None, None, "module", None, st, min(en, st + max_lines - 1), body,
                doc=ex.module_doc if idx == 0 else None)
    return chunks
