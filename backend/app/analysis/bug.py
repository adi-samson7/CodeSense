"""Bug investigation: stack-trace parsing, frame → symbol mapping and evidence gathering."""
from __future__ import annotations

import re
from typing import Any

from sqlalchemy import select

from app.database.session import SessionLocal
from app.graph.store import get_graph_store
from app.models.entities import CodeSymbol, IndexedFile

FRAME_PATTERNS = [
    ("python", re.compile(r'File "(?P<path>[^"]+)", line (?P<line>\d+)(?:, in (?P<func>[\w<>.]+))?')),
    ("javascript", re.compile(r"at (?:(?P<func>[\w$.<>\[\] ]+?) \()?(?P<path>(?:[A-Za-z]:)?[^():\s]+\.(?:js|jsx|ts|tsx|mjs|cjs)):(?P<line>\d+)(?::\d+)?\)?")),
    ("java", re.compile(r"at (?P<func>[\w$.<>]+)\((?P<path>[\w$]+\.(?:java|kt|scala)):(?P<line>\d+)\)")),
    ("csharp", re.compile(r"at (?P<func>[\w.<>`]+)\(.*?\) in (?P<path>.+?\.cs):line (?P<line>\d+)")),
    ("go", re.compile(r"(?P<path>[^\s:]+\.go):(?P<line>\d+)")),
    ("rust", re.compile(r"(?P<path>[^\s:]+\.rs):(?P<line>\d+)(?::\d+)?")),
    ("generic", re.compile(r"(?P<path>[\w./\\-]+\.(?:py|rb|php|c|cc|cpp|h)):(?P<line>\d+)")),
]
ERROR_LINE = re.compile(r"^\s*(?P<type>[A-Z][\w.]*(?:Error|Exception|Warning|Fault|Panic)|panic|Error)\s*[:]\s*(?P<msg>.*)$", re.M)


def parse_stack_trace(text: str) -> dict[str, Any]:
    frames: list[dict] = []
    seen = set()
    for lang, rx in FRAME_PATTERNS:
        for m in rx.finditer(text or ""):
            key = (m.group("path"), m.group("line"))
            if key in seen:
                continue
            seen.add(key)
            frames.append({"language": lang, "path": m.group("path").replace("\\", "/"), "line": int(m.group("line")),
                           "function": (m.groupdict().get("func") or "").strip() or None, "pos": m.start()})
    frames.sort(key=lambda f: f["pos"])
    errors = [{"type": m.group("type"), "message": m.group("msg").strip()} for m in ERROR_LINE.finditer(text or "")]
    return {"frames": frames, "errors": errors[-3:]}


def _match_file(path: str, known: list[str]) -> str | None:
    p = path.lstrip("./")
    if p in known:
        return p
    parts = [x for x in p.split("/") if x]
    min_segments = 1 if len(parts) == 1 else 2  # a bare filename match is too weak for absolute paths
    for i in range(len(parts)):
        suffix_parts = parts[i:]
        if len(suffix_parts) < min_segments:
            break
        suffix = "/".join(suffix_parts)
        hits = [k for k in known if k == suffix or k.endswith("/" + suffix)]
        if len(hits) == 1:
            return hits[0]
        if len(hits) > 1:
            return None  # ambiguous: don't guess
    return None


def map_frames(repo_id: str, frames: list[dict]) -> list[dict]:
    with SessionLocal() as db:
        known = list(db.scalars(select(IndexedFile.path).where(IndexedFile.repo_id == repo_id)))
        out = []
        for f in frames:
            repo_path = _match_file(f["path"], known)
            sym = None
            if repo_path:
                rows = db.scalars(select(CodeSymbol).where(
                    CodeSymbol.repo_id == repo_id, CodeSymbol.file_path == repo_path,
                    CodeSymbol.start_line <= f["line"], CodeSymbol.end_line >= f["line"],
                    CodeSymbol.kind.in_(["Function", "Method", "Test", "Class"]))).all()
                if rows:
                    best = min(rows, key=lambda r: r.end_line - r.start_line)
                    sym = {"id": best.id, "name": best.name, "qualified_name": best.qualified_name, "kind": best.kind,
                           "start_line": best.start_line, "end_line": best.end_line}
            out.append({**f, "repo_path": repo_path, "in_repo": repo_path is not None, "symbol": sym})
    return out


def investigation_context(repo_id: str, mapped: list[dict]) -> dict[str, Any]:
    """Neighbourhood of the in-repo frames: callers, callees and tests."""
    store = get_graph_store()
    g = store.nx_graph(repo_id)
    related: dict[str, dict] = {}
    tests: dict[str, dict] = {}
    for f in mapped:
        sid = (f.get("symbol") or {}).get("id")
        if not sid or sid not in g:
            continue
        for u, _, e in g.in_edges(sid, data=True):
            d = g.nodes[u]
            if e["type"] == "TESTS" or d["kind"] == "Test":
                tests[u] = {"id": u, "name": d["name"], "file_path": d.get("file_path")}
            elif e["type"] == "CALLS":
                related[u] = {"id": u, "name": (d.get("props") or {}).get("qualified_name") or d["name"], "relation": "caller",
                              "file_path": d.get("file_path"), "line": e.get("line")}
        for _, v, e in g.out_edges(sid, data=True):
            if e["type"] in {"CALLS", "READS_FROM", "WRITES_TO"}:
                d = g.nodes[v]
                related.setdefault(v, {"id": v, "name": (d.get("props") or {}).get("qualified_name") or d["name"],
                                       "relation": "callee" if e["type"] == "CALLS" else e["type"].lower(),
                                       "file_path": d.get("file_path"), "line": e.get("line")})
    return {"related": list(related.values())[:40], "tests": list(tests.values())[:20]}
