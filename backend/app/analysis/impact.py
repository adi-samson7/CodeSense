"""Change impact analysis: reverse dependency traversal with explainable risk scoring.

Reports *potential* impact derived from static relationships. Nothing here claims a change
will definitely break a dependent; heuristic edges are flagged as such.
"""
from __future__ import annotations

from collections import deque
from typing import Any

import networkx as nx

from app.core.errors import NotFound
from app.graph.store import get_graph_store

# edge type -> direction in which impact propagates ("in": source depends on target)
REVERSE_EDGES = {"CALLS", "IMPORTS", "EXTENDS", "IMPLEMENTS", "USES", "REFERENCES", "TESTS", "READS_FROM", "WRITES_TO"}
FORWARD_EDGES = {"HANDLES"}  # handler change affects the endpoint it handles
CODE_KINDS = {"Function", "Method", "Class", "Interface", "DatabaseModel", "Test", "ApiEndpoint", "File", "Variable", "DatabaseTable"}


def _brief(g, n: str) -> dict[str, Any]:
    d = g.nodes[n]
    p = d.get("props") or {}
    return {"id": n, "name": d["name"], "kind": d["kind"], "file_path": d.get("file_path"),
            "qualified_name": p.get("qualified_name") or d["name"], "start_line": p.get("start_line"),
            "end_line": p.get("end_line")}


def _targets_for(g, node_id: str) -> list[str]:
    """A file or class is impacted through everything it defines."""
    d = g.nodes[node_id]
    out = [node_id]
    if d["kind"] in {"File", "Class", "Interface", "DatabaseModel"}:
        stack = [node_id]
        while stack:
            cur = stack.pop()
            for _, v, e in g.out_edges(cur, data=True):
                if e["type"] == "DEFINES" and v not in out:
                    out.append(v)
                    stack.append(v)
    return out


def _dependents(g, n: str):
    for u, _, e in g.in_edges(n, data=True):
        if e["type"] in REVERSE_EDGES:
            yield u, e
    for _, v, e in g.out_edges(n, data=True):
        if e["type"] in FORWARD_EDGES:
            yield v, e


def analyze_impact(repo_id: str, node_id: str, max_depth: int = 4, max_nodes: int = 400) -> dict[str, Any]:
    store = get_graph_store()
    g = store.nx_graph(repo_id)
    if node_id not in g:
        raise NotFound("Symbol not found in the knowledge graph")
    target = _brief(g, node_id)
    roots = _targets_for(g, node_id)
    root_set = set(roots)

    dist: dict[str, int] = {r: 0 for r in roots}
    parent: dict[str, tuple[str, dict]] = {}
    q = deque(roots)
    truncated = False
    while q:
        cur = q.popleft()
        if dist[cur] >= max_depth:
            continue
        for dep, e in _dependents(g, cur):
            if dep in dist or g.nodes[dep]["kind"] not in CODE_KINDS:
                continue
            if len(dist) >= max_nodes:
                truncated = True
                break
            dist[dep] = dist[cur] + 1
            parent[dep] = (cur, e)
            q.append(dep)

    def path_to(n: str) -> list[dict]:
        steps = []
        cur = n
        while cur in parent:
            prev, e = parent[cur]
            steps.append({"from": _brief(g, cur)["qualified_name"], "type": e["type"], "to": _brief(g, prev)["qualified_name"],
                          "file_path": e.get("file_path"), "line": e.get("line"), "resolution": e.get("resolution")})
            cur = prev
        return steps

    def weakest(n: str) -> str:
        res = "exact"
        cur = n
        order = {"exact": 0, "qualified": 1, "heuristic": 2, "unresolved": 3}
        while cur in parent:
            prev, e = parent[cur]
            r = e.get("resolution") or "exact"
            if order.get(r, 0) > order[res]:
                res = r
            cur = prev
        return res

    direct, indirect = [], []
    for n, d in dist.items():
        if n in root_set:
            continue
        item = {**_brief(g, n), "distance": d, "via": parent[n][1]["type"], "line": parent[n][1].get("line"),
                "certainty": "inferred" if weakest(n) in {"heuristic", "unresolved"} else "static"}
        (direct if d == 1 else indirect).append(item)
    direct.sort(key=lambda x: (x["kind"] != "ApiEndpoint", x["file_path"] or ""))
    indirect.sort(key=lambda x: (x["distance"], x["file_path"] or ""))

    affected = [n for n in dist if n not in root_set]
    affected_files = sorted({g.nodes[n].get("file_path") for n in affected if g.nodes[n].get("file_path")} - {target["file_path"]})
    apis = [{**_brief(g, n), "distance": dist[n], "path": path_to(n)} for n in affected if g.nodes[n]["kind"] == "ApiEndpoint"]
    for r in roots:  # endpoint defined directly by the target
        if g.nodes[r]["kind"] == "ApiEndpoint":
            apis.append({**_brief(g, r), "distance": 0, "path": []})
    tests = {n for n in affected if g.nodes[n]["kind"] == "Test"}
    for r in roots:
        for u, _, e in g.in_edges(r, data=True):
            if e["type"] == "TESTS" and g.nodes[u]["kind"] in {"Test", "File"}:
                tests.add(u)
    direct_tests = {u for r in roots for u, _, e in g.in_edges(r, data=True) if e["type"] == "TESTS"}
    test_items = [{**_brief(g, t), "direct": t in direct_tests} for t in tests]
    test_items.sort(key=lambda t: (not t["direct"], t["file_path"] or ""))

    # ------------------------------------------------------------- risk signals
    file_graph = nx.DiGraph()
    for u, v, e in g.edges(data=True):
        if e["type"] == "IMPORTS" and g.nodes[u]["kind"] == "File" and g.nodes[v]["kind"] == "File":
            file_graph.add_edge(u, v)
    centrality = 0.0
    target_file = next((n for n, d in g.nodes(data=True) if d["kind"] == "File" and d.get("file_path") == target["file_path"]), None)
    if target_file and target_file in file_graph and file_graph.number_of_edges():
        pr = nx.pagerank(file_graph)
        ranked = sorted(pr.values(), reverse=True)
        pos = ranked.index(pr[target_file])
        centrality = 1 - pos / max(len(ranked) - 1, 1)
    heuristic_share = (sum(1 for i in direct + indirect if i["certainty"] == "inferred") / len(affected)) if affected else 0.0
    signals = [
        {"name": "Direct dependents", "value": len(direct), "points": min(len(direct) * 4, 24),
         "explanation": "Symbols/files that reference the target directly"},
        {"name": "Transitive dependents", "value": len(indirect), "points": min(len(indirect) * 1.5, 18),
         "explanation": f"Reached within {max_depth} hops of reverse dependencies"},
        {"name": "Affected files", "value": len(affected_files), "points": min(len(affected_files) * 2, 14),
         "explanation": "Distinct files containing dependents"},
        {"name": "Affected API endpoints", "value": len(apis), "points": min(len(apis) * 6, 18),
         "explanation": "Public HTTP surface reachable from the change"},
        {"name": "Architectural centrality", "value": round(centrality, 2), "points": round(centrality * 12, 1),
         "explanation": "PageRank percentile of the target's file in the import graph"},
        {"name": "Test coverage (static)", "value": len(direct_tests),
         "points": 0 if direct_tests else (8 if affected else 3),
         "explanation": "Tests that call the target directly; missing tests raise risk"},
    ]
    score = round(sum(s["points"] for s in signals), 1)
    level = "low" if score < 20 else "medium" if score < 40 else "high" if score < 60 else "critical"

    suggested = [f"{t['file_path']}::{t['name']}" for t in test_items[:15]]
    recommendations = []
    if not direct_tests:
        recommendations.append(f"No test calls `{target['qualified_name']}` directly — add a focused unit test before changing it.")
    for a in apis[:5]:
        recommendations.append(f"Exercise endpoint `{a['name']}` (integration/API test).")
    for dnt in direct[:5]:
        if dnt["kind"] in {"Function", "Method"}:
            recommendations.append(f"Re-check call site in `{dnt['qualified_name']}` ({dnt['file_path']}:{dnt.get('line') or dnt.get('start_line')}).")

    return {
        "target": target,
        "included_symbols": [_brief(g, r) for r in roots[1:30]],
        "direct_dependents": direct[:200],
        "indirect_dependents": indirect[:300],
        "affected_files": affected_files,
        "affected_apis": apis[:50],
        "related_tests": test_items[:50],
        "dependency_paths": [{"to": _brief(g, n)["qualified_name"], "kind": g.nodes[n]["kind"], "steps": path_to(n)}
                             for n in sorted(affected, key=lambda x: -dist[x])[:12]],
        "risk": {"level": level, "score": score, "signals": signals, "heuristic_share": round(heuristic_share, 2),
                 "note": "Potential impact from static analysis — not confirmed breakage. "
                         "Dependents marked 'inferred' rely on heuristic resolution."},
        "suggested_tests": suggested,
        "recommendations": recommendations,
        "truncated": truncated,
        "graph": {
            "nodes": [_brief(g, n) | {"distance": dist[n]} for n in list(dist)[:150]],
            "edges": [{"source": n, "target": parent[n][0], "type": parent[n][1]["type"],
                       "resolution": parent[n][1].get("resolution")} for n in list(dist)[:150] if n in parent],
        },
    }
