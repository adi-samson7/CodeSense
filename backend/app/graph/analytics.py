"""Graph analytics with NetworkX: centrality, coupling, cycles, depth and test coverage."""
from __future__ import annotations

from itertools import islice
from typing import Any

import networkx as nx

from app.graph.model import CALLABLE_KINDS


def _file_import_graph(g: nx.MultiDiGraph) -> nx.DiGraph:
    fg = nx.DiGraph()
    for n, d in g.nodes(data=True):
        if d["kind"] == "File" and (d.get("props") or {}).get("language") not in {"json", "yaml", "markdown", "toml"}:
            fg.add_node(n)
    for u, v, d in g.edges(data=True):
        if d["type"] == "IMPORTS" and u in fg and v in fg and u != v:
            fg.add_edge(u, v)
    return fg


def _call_graph(g: nx.MultiDiGraph) -> nx.DiGraph:
    cg = nx.DiGraph()
    for n, d in g.nodes(data=True):
        if d["kind"] in CALLABLE_KINDS:
            cg.add_node(n)
    for u, v, d in g.edges(data=True):
        if d["type"] == "CALLS" and u in cg and v in cg and u != v:
            cg.add_edge(u, v, confidence=d.get("confidence", 1.0))
    return cg


def _brief(g: nx.MultiDiGraph, n: str, **extra) -> dict[str, Any]:
    d = g.nodes[n]
    props = d.get("props") or {}
    return {"id": n, "name": d["name"], "kind": d["kind"], "file_path": d.get("file_path"),
            "qualified_name": props.get("qualified_name"), "start_line": props.get("start_line"), **extra}


def find_cycles(g: nx.MultiDiGraph, limit: int = 25) -> list[list[dict]]:
    fg = _file_import_graph(g)
    cycles = []
    for scc in nx.strongly_connected_components(fg):
        if len(scc) < 2:
            continue
        sub = fg.subgraph(scc)
        for cyc in islice(nx.simple_cycles(sub), 5):
            cycles.append([_brief(g, n) for n in cyc])
            if len(cycles) >= limit:
                return cycles
    return cycles


def dependency_depth(g: nx.MultiDiGraph) -> dict[str, Any]:
    fg = _file_import_graph(g)
    if fg.number_of_nodes() == 0:
        return {"max_depth": 0, "chain": []}
    cond = nx.condensation(fg)
    path = nx.dag_longest_path(cond)
    members = cond.graph["mapping"]
    inv: dict[int, list[str]] = {}
    for node, comp in members.items():
        inv.setdefault(comp, []).append(node)
    chain = [_brief(g, inv[c][0]) for c in path]
    return {"max_depth": max(len(path) - 1, 0), "chain": chain}


def compute_analytics(g: nx.MultiDiGraph, top: int = 10) -> dict[str, Any]:
    fg = _file_import_graph(g)
    cg = _call_graph(g)

    most_connected = sorted(fg.nodes, key=lambda n: -(fg.in_degree(n) + fg.out_degree(n)))[:top]
    most_depended_files = sorted(fg.nodes, key=lambda n: -fg.in_degree(n))[:top]
    most_called = sorted(cg.nodes, key=lambda n: -cg.in_degree(n))[:top]

    coupling = []
    for n in fg.nodes:
        fan_in, fan_out = fg.in_degree(n), fg.out_degree(n)
        if fan_in + fan_out == 0:
            continue
        instability = fan_out / (fan_in + fan_out)
        coupling.append((fan_in * fan_out, n, fan_in, fan_out, instability))
    coupling.sort(key=lambda x: -x[0])

    isolated = [n for n in fg.nodes if fg.degree(n) == 0]

    centrality: dict[str, float] = {}
    if fg.number_of_edges():
        try:
            centrality = nx.pagerank(fg, alpha=0.85, max_iter=200)
        except nx.PowerIterationFailedConvergence:  # pragma: no cover
            centrality = nx.degree_centrality(fg)
    between = nx.betweenness_centrality(cg, k=min(200, cg.number_of_nodes()) or None, seed=7) if cg.number_of_edges() else {}

    return {
        "most_connected_files": [_brief(g, n, degree=fg.degree(n), fan_in=fg.in_degree(n), fan_out=fg.out_degree(n)) for n in most_connected if fg.degree(n)],
        "most_depended_upon_files": [_brief(g, n, dependents=fg.in_degree(n)) for n in most_depended_files if fg.in_degree(n)],
        "most_called_functions": [_brief(g, n, callers=cg.in_degree(n)) for n in most_called if cg.in_degree(n)],
        "high_coupling": [_brief(g, n, fan_in=fi, fan_out=fo, instability=round(ins, 2), score=s) for s, n, fi, fo, ins in coupling[:top]],
        "central_files": [_brief(g, n, pagerank=round(v, 4)) for n, v in sorted(centrality.items(), key=lambda x: -x[1])[:top]],
        "bottleneck_functions": [_brief(g, n, betweenness=round(v, 4)) for n, v in sorted(between.items(), key=lambda x: -x[1])[:top] if v > 0],
        "isolated_files": [_brief(g, n) for n in isolated[:50]],
        "isolated_count": len(isolated),
        "cycles": find_cycles(g),
        "dependency_depth": dependency_depth(g),
        "file_graph": {"nodes": fg.number_of_nodes(), "edges": fg.number_of_edges()},
        "call_graph": {"nodes": cg.number_of_nodes(), "edges": cg.number_of_edges()},
    }


def static_test_coverage(g: nx.MultiDiGraph) -> dict[str, Any]:
    callables = [n for n, d in g.nodes(data=True) if d["kind"] in {"Function", "Method"}]
    tested = set()
    for u, v, d in g.edges(data=True):
        if d["type"] == "TESTS":
            tested.add(v)
    # a function reached (1 hop) by a tested function counts as indirectly covered
    covered_direct = [n for n in callables if n in tested]
    indirect = set()
    for n in covered_direct:
        for _, v, d in g.out_edges(n, data=True):
            if d["type"] == "CALLS":
                indirect.add(v)
    files = [n for n, d in g.nodes(data=True) if d["kind"] == "File"]
    tested_files = {v for u, v, d in g.edges(data=True) if d["type"] == "TESTS" and g.nodes[v]["kind"] == "File"}
    tests = [n for n, d in g.nodes(data=True) if d["kind"] == "Test"]
    return {
        "functions": len(callables), "directly_tested": len(covered_direct),
        "indirectly_reached": len(indirect - set(covered_direct)),
        "ratio_direct": round(len(covered_direct) / len(callables), 3) if callables else None,
        "test_count": len(tests), "files_with_tests": len(tested_files), "files": len(files),
        "note": "Static estimate from TESTS/CALLS edges; not runtime coverage.",
    }


def architecture_health(g: nx.MultiDiGraph, large_file_lines: int = 600) -> dict[str, Any]:
    a = compute_analytics(g)
    large = []
    for n, d in g.nodes(data=True):
        if d["kind"] == "File":
            lines = (d.get("props") or {}).get("lines") or 0
            defs = sum(1 for _, _, e in g.out_edges(n, data=True) if e["type"] == "DEFINES")
            if lines >= large_file_lines or defs >= 40:
                large.append(_brief(g, n, lines=lines, definitions=defs))
    large.sort(key=lambda x: -x["lines"])
    big_classes = []
    for n, d in g.nodes(data=True):
        if d["kind"] in {"Class", "DatabaseModel"}:
            methods = sum(1 for _, v, e in g.out_edges(n, data=True) if e["type"] == "DEFINES" and g.nodes[v]["kind"] == "Method")
            if methods >= 20:
                big_classes.append(_brief(g, n, methods=methods))
    coverage = static_test_coverage(g)
    findings = []
    if a["cycles"]:
        findings.append({"severity": "high", "title": f"{len(a['cycles'])} circular import chain(s)",
                         "detail": "Circular imports make modules hard to change and test independently.", "category": "cycles"})
    depth = a["dependency_depth"]["max_depth"]
    if depth >= 8:
        findings.append({"severity": "medium", "title": f"Deep dependency chain ({depth} levels)",
                         "detail": "Long import chains increase the blast radius of low-level changes.", "category": "depth"})
    for item in a["high_coupling"][:3]:
        if item["score"] >= 12:
            findings.append({"severity": "medium", "title": f"High coupling: {item['file_path']}",
                             "detail": f"fan-in {item['fan_in']} × fan-out {item['fan_out']}", "category": "coupling",
                             "node_id": item["id"]})
    for item in large[:5]:
        findings.append({"severity": "low", "title": f"Large module: {item['file_path']}",
                         "detail": f"{item['lines']} lines, {item['definitions']} definitions", "category": "size",
                         "node_id": item["id"]})
    for item in big_classes[:5]:
        findings.append({"severity": "low", "title": f"Large class: {item['name']}",
                         "detail": f"{item['methods']} methods", "category": "size", "node_id": item["id"]})
    if coverage["ratio_direct"] is not None and coverage["functions"] >= 10 and coverage["ratio_direct"] < 0.2:
        findings.append({"severity": "medium", "title": f"Low static test reach ({int(coverage['ratio_direct'] * 100)}% of functions)",
                         "detail": coverage["note"], "category": "tests"})
    for item in a["bottleneck_functions"][:3]:
        findings.append({"severity": "info", "title": f"Potential bottleneck: {item['name']}",
                         "detail": f"High betweenness ({item['betweenness']}) in the call graph", "category": "bottleneck",
                         "node_id": item["id"]})
    penalty = sum({"high": 15, "medium": 7, "low": 3, "info": 0}[f["severity"]] for f in findings)
    return {"score": max(0, 100 - penalty), "findings": findings, "large_files": large[:20],
            "large_classes": big_classes[:20], "coverage": coverage, "analytics": a,
            "score_note": "100 minus weighted penalties per finding (high 15, medium 7, low 3)."}
