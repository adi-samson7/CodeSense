"""Graph storage.

``EmbeddedGraphStore`` persists nodes/edges in SQLite and serves traversals from a cached
NetworkX graph. ``Neo4jGraphStore`` additionally mirrors the graph into Neo4j and serves
neighbourhood, path and search queries with Cypher. The SQLite tables are always written so
the three storage layers can be reconciled (``resync``) after a crash or backend switch.
"""
from __future__ import annotations

import json
import logging
import threading
from collections import deque
from typing import Any, Iterable

import networkx as nx
from sqlalchemy import delete, select

from app.core.config import get_settings
from app.database.session import SessionLocal
from app.graph.model import EDGE_TYPES, NODE_KINDS, GraphData
from app.models.entities import GraphEdgeRow, GraphNodeRow

log = logging.getLogger(__name__)


def _node_dict(row: GraphNodeRow) -> dict[str, Any]:
    return {"id": row.id, "kind": row.kind, "name": row.name, "file_path": row.file_path, "props": row.props or {}}


def _edge_dict(row: GraphEdgeRow) -> dict[str, Any]:
    return {
        "id": row.id, "source": row.source, "target": row.target, "type": row.type, "file_path": row.file_path,
        "line": row.line, "confidence": row.confidence, "resolution": row.resolution, "method": row.method,
        "props": row.props or {},
    }


class EmbeddedGraphStore:
    backend = "embedded"

    def __init__(self) -> None:
        self._cache: dict[str, nx.MultiDiGraph] = {}
        self._lock = threading.Lock()

    # ---------------------------------------------------------------- write
    def sync(self, repo_id: str, graph: GraphData) -> dict[str, int]:
        """Diff-based upsert: unchanged rows untouched, stale rows deleted."""
        new_nodes = {n.id: n.as_dict() for n in graph.nodes.values()}
        new_edges = {}
        for e in graph.edges.values():
            if e.source in new_nodes and e.target in new_nodes:
                d = e.as_dict(repo_id)
                new_edges[d["id"]] = d
        stats = {"nodes_added": 0, "nodes_updated": 0, "nodes_removed": 0,
                 "edges_added": 0, "edges_updated": 0, "edges_removed": 0}
        with SessionLocal() as db:
            existing_nodes = {r.id: r for r in db.scalars(select(GraphNodeRow).where(GraphNodeRow.repo_id == repo_id))}
            existing_edges = {r.id: r for r in db.scalars(select(GraphEdgeRow).where(GraphEdgeRow.repo_id == repo_id))}

            stale_e = [i for i in existing_edges if i not in new_edges]
            for chunk in _chunks(stale_e, 500):
                db.execute(delete(GraphEdgeRow).where(GraphEdgeRow.id.in_(chunk)))
            stats["edges_removed"] = len(stale_e)
            stale_n = [i for i in existing_nodes if i not in new_nodes]
            for chunk in _chunks(stale_n, 500):
                db.execute(delete(GraphNodeRow).where(GraphNodeRow.id.in_(chunk)))
            stats["nodes_removed"] = len(stale_n)

            for nid, d in new_nodes.items():
                row = existing_nodes.get(nid)
                if row is None:
                    db.add(GraphNodeRow(id=nid, repo_id=repo_id, kind=d["kind"], name=d["name"][:2000],
                                        file_path=d["file_path"], props=d["props"]))
                    stats["nodes_added"] += 1
                elif (row.kind, row.name, row.file_path, _j(row.props)) != (d["kind"], d["name"][:2000], d["file_path"], _j(d["props"])):
                    row.kind, row.name, row.file_path, row.props = d["kind"], d["name"][:2000], d["file_path"], d["props"]
                    stats["nodes_updated"] += 1
            db.flush()
            for eid, d in new_edges.items():
                row = existing_edges.get(eid)
                fields = dict(source=d["source"], target=d["target"], type=d["type"], file_path=d["file_path"],
                              line=d["line"], confidence=d["confidence"], resolution=d["resolution"],
                              method=d["method"], props=d["props"])
                if row is None:
                    db.add(GraphEdgeRow(id=eid, repo_id=repo_id, **fields))
                    stats["edges_added"] += 1
                elif any(getattr(row, k) != v for k, v in fields.items() if k != "props") or _j(row.props) != _j(d["props"]):
                    for k, v in fields.items():
                        setattr(row, k, v)
                    stats["edges_updated"] += 1
            db.commit()
        self.invalidate(repo_id)
        return stats

    def delete_repo(self, repo_id: str) -> None:
        with SessionLocal() as db:
            db.execute(delete(GraphEdgeRow).where(GraphEdgeRow.repo_id == repo_id))
            db.execute(delete(GraphNodeRow).where(GraphNodeRow.repo_id == repo_id))
            db.commit()
        self.invalidate(repo_id)

    def invalidate(self, repo_id: str) -> None:
        with self._lock:
            self._cache.pop(repo_id, None)

    # ---------------------------------------------------------------- read
    def nx_graph(self, repo_id: str) -> nx.MultiDiGraph:
        with self._lock:
            g = self._cache.get(repo_id)
        if g is not None:
            return g
        g = nx.MultiDiGraph()
        with SessionLocal() as db:
            for r in db.scalars(select(GraphNodeRow).where(GraphNodeRow.repo_id == repo_id)):
                g.add_node(r.id, **_node_dict(r))
            for r in db.scalars(select(GraphEdgeRow).where(GraphEdgeRow.repo_id == repo_id)):
                if r.source in g and r.target in g:
                    g.add_edge(r.source, r.target, key=r.type, **_edge_dict(r))
        with self._lock:
            self._cache[repo_id] = g
        return g

    def counts(self, repo_id: str) -> dict[str, Any]:
        g = self.nx_graph(repo_id)
        nodes: dict[str, int] = {}
        for _, d in g.nodes(data=True):
            nodes[d["kind"]] = nodes.get(d["kind"], 0) + 1
        edges: dict[str, int] = {}
        for _, _, d in g.edges(data=True):
            edges[d["type"]] = edges.get(d["type"], 0) + 1
        return {"nodes": nodes, "edges": edges, "total_nodes": g.number_of_nodes(), "total_edges": g.number_of_edges()}

    def get_node(self, repo_id: str, node_id: str) -> dict[str, Any] | None:
        g = self.nx_graph(repo_id)
        return dict(g.nodes[node_id]) if node_id in g else None

    def get_nodes(self, repo_id: str, ids: Iterable[str]) -> list[dict[str, Any]]:
        g = self.nx_graph(repo_id)
        return [dict(g.nodes[i]) for i in ids if i in g]

    def search(self, repo_id: str, query: str, kinds: list[str] | None = None, limit: int = 20) -> list[dict[str, Any]]:
        g = self.nx_graph(repo_id)
        q = query.lower().strip()
        if not q:
            return []
        scored = []
        for nid, d in g.nodes(data=True):
            if kinds and d["kind"] not in kinds:
                continue
            name = (d.get("name") or "").lower()
            qual = (d.get("props", {}).get("qualified_name") or "").lower()
            path = (d.get("file_path") or "").lower()
            if name == q or qual == q:
                s = 100
            elif name.startswith(q):
                s = 60
            elif q in name or q in qual:
                s = 40
            elif q in path:
                s = 10
            else:
                continue
            s += min(g.degree(nid), 20) * 0.5
            scored.append((s, nid))
        scored.sort(key=lambda x: -x[0])
        return [dict(g.nodes[n]) for _, n in scored[:limit]]

    def edges_of(self, repo_id: str, node_id: str, direction: str = "both", edge_types: list[str] | None = None) -> list[dict]:
        g = self.nx_graph(repo_id)
        if node_id not in g:
            return []
        out = []
        if direction in {"out", "both"}:
            out += [d for _, _, d in g.out_edges(node_id, data=True)]
        if direction in {"in", "both"}:
            out += [d for _, _, d in g.in_edges(node_id, data=True)]
        if edge_types:
            out = [e for e in out if e["type"] in edge_types]
        return [dict(e) for e in out]

    def neighbors(self, repo_id: str, node_ids: list[str], *, direction: str = "both", depth: int = 1,
                  edge_types: list[str] | None = None, node_kinds: list[str] | None = None,
                  limit: int | None = None) -> dict[str, Any]:
        g = self.nx_graph(repo_id)
        limit = limit or get_settings().graph_query_limit
        seen: set[str] = {n for n in node_ids if n in g}
        frontier = deque((n, 0) for n in seen)
        edges: dict[str, dict] = {}
        truncated = False
        while frontier:
            nid, dist = frontier.popleft()
            if dist >= depth:
                continue
            candidates = []
            if direction in {"out", "both"}:
                candidates += [(v, d) for _, v, d in g.out_edges(nid, data=True)]
            if direction in {"in", "both"}:
                candidates += [(u, d) for u, _, d in g.in_edges(nid, data=True)]
            for other, d in candidates:
                if edge_types and d["type"] not in edge_types:
                    continue
                if node_kinds and g.nodes[other]["kind"] not in node_kinds and other not in node_ids:
                    continue
                if other not in seen:
                    if len(seen) >= limit:
                        truncated = True
                        continue
                    seen.add(other)
                    frontier.append((other, dist + 1))
                edges[d["id"]] = dict(d)
        return {"nodes": [dict(g.nodes[n]) for n in seen], "edges": list(edges.values()), "truncated": truncated}

    def subgraph(self, repo_id: str, *, node_kinds: list[str] | None, edge_types: list[str] | None,
                 limit: int | None = None, rank_by_degree: bool = True) -> dict[str, Any]:
        g = self.nx_graph(repo_id)
        limit = limit or get_settings().graph_query_limit
        nodes = [n for n, d in g.nodes(data=True) if not node_kinds or d["kind"] in node_kinds]
        truncated = len(nodes) > limit
        if truncated and rank_by_degree:
            nodes.sort(key=lambda n: -g.degree(n))
        keep = set(nodes[:limit])
        edges = [dict(d) for u, v, d in g.edges(data=True)
                 if u in keep and v in keep and (not edge_types or d["type"] in edge_types)]
        return {"nodes": [dict(g.nodes[n]) for n in keep], "edges": edges, "truncated": truncated,
                "total_matching_nodes": len(nodes)}

    def shortest_path(self, repo_id: str, source: str, target: str, *, edge_types: list[str] | None = None,
                      directed: bool = False, max_depth: int = 12) -> dict[str, Any] | None:
        g = self.nx_graph(repo_id)
        if source not in g or target not in g:
            return None
        view = g
        if edge_types:
            view = nx.subgraph_view(g, filter_edge=lambda u, v, k: g.edges[u, v, k]["type"] in edge_types)
        base = view if directed else view.to_undirected(as_view=True)
        try:
            path = nx.shortest_path(base, source, target)
        except (nx.NetworkXNoPath, nx.NodeNotFound):
            return None
        if len(path) - 1 > max_depth:
            return None
        edges = []
        for a, b in zip(path, path[1:]):
            data = g.get_edge_data(a, b) or g.get_edge_data(b, a) or {}
            chosen = next((d for d in data.values() if not edge_types or d["type"] in edge_types), None)
            if chosen:
                edges.append(dict(chosen))
        return {"nodes": [dict(g.nodes[n]) for n in path], "edges": edges, "length": len(path) - 1}

    def health(self) -> dict[str, Any]:
        with SessionLocal() as db:
            db.execute(select(GraphNodeRow.id).limit(1))
        return {"status": "ok", "backend": self.backend}


class Neo4jGraphStore(EmbeddedGraphStore):
    backend = "neo4j"

    def __init__(self) -> None:
        super().__init__()
        from neo4j import GraphDatabase

        s = get_settings()
        self._driver = GraphDatabase.driver(s.neo4j_uri, auth=(s.neo4j_user, s.neo4j_password),
                                            connection_timeout=5, max_connection_pool_size=20)
        self._schema_ready = False

    def _ensure_schema(self) -> None:
        if self._schema_ready:
            return
        with self._driver.session() as s:
            s.run("CREATE CONSTRAINT codesense_node_id IF NOT EXISTS FOR (n:CodeNode) REQUIRE n.id IS UNIQUE")
            s.run("CREATE INDEX codesense_node_repo IF NOT EXISTS FOR (n:CodeNode) ON (n.repo_id)")
            s.run("CREATE INDEX codesense_node_name IF NOT EXISTS FOR (n:CodeNode) ON (n.name)")
        self._schema_ready = True

    def sync(self, repo_id: str, graph: GraphData) -> dict[str, int]:
        stats = super().sync(repo_id, graph)
        self.push_to_neo4j(repo_id)
        return stats

    def push_to_neo4j(self, repo_id: str) -> None:
        """Reconcile Neo4j with the SQLite mirror for one repository."""
        self._ensure_schema()
        g = super().nx_graph(repo_id)
        by_kind: dict[str, list[dict]] = {}
        for nid, d in g.nodes(data=True):
            if d["kind"] not in NODE_KINDS:
                continue
            by_kind.setdefault(d["kind"], []).append({
                "id": nid, "repo_id": repo_id, "name": d["name"], "file_path": d.get("file_path"),
                "props_json": json.dumps(d.get("props") or {}),
                "start_line": (d.get("props") or {}).get("start_line"),
            })
        by_type: dict[str, list[dict]] = {}
        for u, v, d in g.edges(data=True):
            if d["type"] not in EDGE_TYPES:
                continue
            by_type.setdefault(d["type"], []).append({
                "id": d["id"], "source": u, "target": v, "repo_id": repo_id, "file_path": d.get("file_path"),
                "line": d.get("line"), "confidence": d.get("confidence"), "resolution": d.get("resolution"),
                "method": d.get("method"), "props_json": json.dumps(d.get("props") or {}),
            })
        node_ids = [n for n in g.nodes]
        edge_ids = [d["id"] for _, _, d in g.edges(data=True)]
        with self._driver.session() as s:
            s.run("MATCH ()-[r]->() WHERE r.repo_id = $repo AND NOT r.id IN $ids DELETE r", repo=repo_id, ids=edge_ids)
            s.run("MATCH (n:CodeNode {repo_id: $repo}) WHERE NOT n.id IN $ids DETACH DELETE n", repo=repo_id, ids=node_ids)
            for kind, rows in by_kind.items():  # kind is whitelisted via NODE_KINDS
                for chunk in _chunks(rows, 1000):
                    s.run(f"UNWIND $rows AS row MERGE (n:CodeNode {{id: row.id}}) SET n += row, n:`{kind}`", rows=chunk)
            for etype, rows in by_type.items():  # etype is whitelisted via EDGE_TYPES
                for chunk in _chunks(rows, 1000):
                    s.run(
                        f"UNWIND $rows AS row MATCH (a:CodeNode {{id: row.source}}), (b:CodeNode {{id: row.target}}) "
                        f"MERGE (a)-[r:`{etype}` {{id: row.id}}]->(b) SET r += row",
                        rows=chunk,
                    )

    def delete_repo(self, repo_id: str) -> None:
        super().delete_repo(repo_id)
        with self._driver.session() as s:
            s.run("MATCH (n:CodeNode {repo_id: $repo}) DETACH DELETE n", repo=repo_id)

    def _record_node(self, n) -> dict[str, Any]:
        return {"id": n["id"], "kind": next((l for l in n.labels if l != "CodeNode"), "Node"), "name": n["name"],
                "file_path": n.get("file_path"), "props": json.loads(n.get("props_json") or "{}")}

    def neighbors(self, repo_id: str, node_ids: list[str], *, direction: str = "both", depth: int = 1,
                  edge_types: list[str] | None = None, node_kinds: list[str] | None = None,
                  limit: int | None = None) -> dict[str, Any]:
        limit = limit or get_settings().graph_query_limit
        depth = max(1, min(int(depth), 6))
        types = "|".join(f"`{t}`" for t in (edge_types or []) if t in EDGE_TYPES)
        rel = f"[r{':' + types if types else ''}*1..{depth}]"
        pattern = {"out": f"(s)-{rel}->(m)", "in": f"(s)<-{rel}-(m)"}.get(direction, f"(s)-{rel}-(m)")
        query = (
            f"MATCH (s:CodeNode) WHERE s.id IN $ids AND s.repo_id = $repo "
            f"MATCH p = {pattern} WHERE m.repo_id = $repo "
            f"{'AND any(l IN labels(m) WHERE l IN $kinds) ' if node_kinds else ''}"
            f"WITH p LIMIT $limit UNWIND relationships(p) AS rr "
            f"RETURN DISTINCT startNode(rr) AS a, rr, endNode(rr) AS b"
        )
        nodes: dict[str, dict] = {}
        edges: dict[str, dict] = {}
        with self._driver.session() as s:
            for rec in s.run(query, ids=node_ids, repo=repo_id, kinds=node_kinds or [], limit=limit):
                a, r, b = rec["a"], rec["rr"], rec["b"]
                nodes[a["id"]] = self._record_node(a)
                nodes[b["id"]] = self._record_node(b)
                edges[r["id"]] = {"id": r["id"], "source": a["id"], "target": b["id"], "type": r.type,
                                  "file_path": r.get("file_path"), "line": r.get("line"),
                                  "confidence": r.get("confidence"), "resolution": r.get("resolution"),
                                  "method": r.get("method"), "props": json.loads(r.get("props_json") or "{}")}
            for n in self.get_nodes(repo_id, node_ids):
                nodes.setdefault(n["id"], n)
        return {"nodes": list(nodes.values()), "edges": list(edges.values()), "truncated": len(nodes) >= limit}

    def health(self) -> dict[str, Any]:
        self._driver.verify_connectivity()
        return {"status": "ok", "backend": self.backend}


def _chunks(items: list, size: int):
    for i in range(0, len(items), size):
        yield items[i : i + size]


def _j(v: Any) -> str:
    return json.dumps(v, sort_keys=True, default=str)


_store: EmbeddedGraphStore | None = None
_store_lock = threading.Lock()


def get_graph_store() -> EmbeddedGraphStore:
    global _store
    with _store_lock:
        if _store is None:
            if get_settings().graph_backend == "neo4j":
                try:
                    _store = Neo4jGraphStore()
                    _store.health()
                    log.info("Using Neo4j graph backend")
                except Exception as exc:
                    log.error("Neo4j unavailable (%s); falling back to embedded graph store", exc)
                    _store = EmbeddedGraphStore()
            else:
                _store = EmbeddedGraphStore()
        return _store
