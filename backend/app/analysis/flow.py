"""Execution flow tracing over the static call graph (forward traversal from an entry point)."""
from __future__ import annotations

import re
from typing import Any

from app.core.errors import NotFound
from app.graph.store import get_graph_store

FLOW_EDGES = {"CALLS", "READS_FROM", "WRITES_TO", "USES", "REFERENCES"}
ENTRY_KINDS = ["ApiEndpoint", "Function", "Method", "Test"]


def _brief(g, n: str) -> dict[str, Any]:
    d = g.nodes[n]
    p = d.get("props") or {}
    return {"id": n, "name": d["name"], "kind": d["kind"], "file_path": d.get("file_path"),
            "qualified_name": p.get("qualified_name") or d["name"], "start_line": p.get("start_line"),
            "end_line": p.get("end_line"), "signature": p.get("signature")}


def find_entry_points(repo_id: str, query: str, limit: int = 10) -> list[dict]:
    store = get_graph_store()
    g = store.nx_graph(repo_id)
    words = [w.lower() for w in re.findall(r"[A-Za-z]{3,}", query) if w.lower() not in {"the", "what", "when", "happens", "flow", "user", "users", "submit", "submits", "and", "with"}]
    scored = []
    for n, d in g.nodes(data=True):
        if d["kind"] not in ENTRY_KINDS:
            continue
        p = d.get("props") or {}
        hay = f"{d['name']} {p.get('qualified_name', '')} {p.get('route', '')} {d.get('file_path', '')}".lower()
        s = sum(3 if w in d["name"].lower() else 1 for w in words if w in hay)
        if s == 0:
            continue
        if d["kind"] == "ApiEndpoint":
            s += 3
        callers = sum(1 for _, _, e in g.in_edges(n, data=True) if e["type"] in {"CALLS", "REFERENCES"})
        if callers == 0:
            s += 1  # roots of the call graph are natural entry points
        scored.append((s, n))
    scored.sort(key=lambda x: -x[0])
    return [_brief(g, n) | {"score": s} for s, n in scored[:limit]]


def trace_flow(repo_id: str, entry_id: str, max_depth: int = 6, max_steps: int = 80) -> dict[str, Any]:
    store = get_graph_store()
    g = store.nx_graph(repo_id)
    if entry_id not in g:
        raise NotFound("Entry point not found")
    steps: list[dict] = []
    edges: list[dict] = []
    visited: set[str] = set()
    uncertain_count = 0

    def successors(n: str) -> list[tuple[str, dict]]:
        out = []
        d = g.nodes[n]
        if d["kind"] == "ApiEndpoint":
            # endpoint → its handler(s)
            out += [(u, e) for u, _, e in g.in_edges(n, data=True) if e["type"] == "HANDLES"]
        out += [(v, e) for _, v, e in g.out_edges(n, data=True) if e["type"] in FLOW_EDGES]
        out.sort(key=lambda x: (x[1].get("line") or 0))
        return out

    def visit(n: str, depth: int, via: dict | None, certain: bool) -> None:
        nonlocal uncertain_count
        if len(steps) >= max_steps:
            return
        node = _brief(g, n)
        res = (via or {}).get("resolution") or "exact"
        this_certain = certain and res in {"exact", "qualified"}
        step = {
            "order": len(steps) + 1, "depth": depth, "node": node,
            "via": None if via is None else {"type": via["type"], "line": via.get("line"), "file_path": via.get("file_path"),
                                             "resolution": res, "method": via.get("method")},
            "certainty": "static" if this_certain else "uncertain",
            "revisit": n in visited,
            "effects": [],
        }
        props = g.nodes[n].get("props") or {}
        for op in props.get("db_operations", []) or []:
            step["effects"].append({"kind": "database", "detail": op, "certainty": "pattern-detected"})
        for ext in props.get("external_calls", []) or []:
            step["effects"].append({"kind": "external", "detail": ext, "certainty": "pattern-detected"})
        unresolved = props.get("unresolved_calls") or []
        if unresolved:
            step["unresolved_calls"] = unresolved[:10]
        if not this_certain:
            uncertain_count += 1
        steps.append(step)
        if n in visited or depth >= max_depth:
            return
        visited.add(n)
        kind = g.nodes[n]["kind"]
        if kind in {"DatabaseModel", "DatabaseTable", "ExternalDependency", "Variable", "Class"} and depth > 0:
            return
        for nxt, e in successors(n):
            if nxt == n:
                continue
            edges.append({"source": n if e["type"] != "HANDLES" else n, "target": nxt, "type": e["type"],
                          "resolution": e.get("resolution"), "line": e.get("line")})
            visit(nxt, depth + 1, e, this_certain)

    visit(entry_id, 0, None, True)
    node_ids = {s["node"]["id"] for s in steps}
    return {
        "entry": _brief(g, entry_id),
        "steps": steps,
        "graph": {"nodes": [_brief(g, n) for n in node_ids], "edges": [e for e in edges if e["source"] in node_ids and e["target"] in node_ids]},
        "stats": {"steps": len(steps), "uncertain_steps": uncertain_count, "max_depth": max((s["depth"] for s in steps), default=0),
                  "truncated": len(steps) >= max_steps},
        "note": "Derived from static analysis. Dynamic dispatch, callbacks, middleware and runtime configuration may add or remove steps; "
                "'uncertain' steps depend on heuristic resolution.",
    }
