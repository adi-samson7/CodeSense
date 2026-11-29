from __future__ import annotations

from typing import Literal

from fastapi import APIRouter, Depends, Query

from app.api.deps import get_ready_repo
from app.core.errors import AppError, NotFound
from app.graph.analytics import architecture_health, compute_analytics
from app.graph.model import EDGE_TYPES, NODE_KINDS
from app.graph.store import Neo4jGraphStore, get_graph_store
from app.models.entities import Repository

router = APIRouter(prefix="/api/repositories/{repo_id}/graph", tags=["graph"])

VIEWS = {
    "overview": (["Module", "ApiEndpoint", "DatabaseModel", "ExternalDependency"], ["DEPENDS_ON", "EXPOSES", "USES", "READS_FROM", "WRITES_TO"]),
    "files": (["File"], ["IMPORTS"]),
    "calls": (["Function", "Method", "Test", "ApiEndpoint"], ["CALLS", "HANDLES"]),
    "classes": (["Class", "Interface", "DatabaseModel"], ["EXTENDS", "IMPLEMENTS"]),
    "modules": (["Module"], ["DEPENDS_ON"]),
    "api": (["ApiEndpoint", "Function", "Method", "DatabaseModel", "DatabaseTable"], ["HANDLES", "REFERENCES", "CALLS", "READS_FROM", "WRITES_TO"]),
}


def _validate(kinds: list[str] | None, types: list[str] | None) -> None:
    bad = [k for k in kinds or [] if k not in NODE_KINDS] + [t for t in types or [] if t not in EDGE_TYPES]
    if bad:
        raise AppError(f"Unknown node kinds / edge types: {', '.join(bad)}", status_code=422)


@router.get("")
def get_graph(view: Literal["overview", "files", "calls", "classes", "modules", "api", "custom"] = "overview",
              node_kinds: list[str] | None = Query(None), edge_types: list[str] | None = Query(None),
              limit: int = Query(300, ge=1, le=3000), repo: Repository = Depends(get_ready_repo)):
    _validate(node_kinds, edge_types)
    store = get_graph_store()
    if view == "custom":
        kinds, types = node_kinds, edge_types
    else:
        kinds, types = VIEWS[view]
        kinds = node_kinds or kinds
        types = edge_types or types
    sub = store.subgraph(repo.id, node_kinds=kinds, edge_types=types, limit=limit)
    if view == "api":
        # keep only functions connected to endpoints (handlers and what they call)
        endpoint_ids = {n["id"] for n in sub["nodes"] if n["kind"] == "ApiEndpoint"}
        neigh = store.neighbors(repo.id, list(endpoint_ids), depth=3, direction="both", edge_types=types, limit=limit)
        sub = {**neigh, "total_matching_nodes": len(neigh["nodes"])}
    elif view in {"calls", "classes", "files"}:
        connected = {e["source"] for e in sub["edges"]} | {e["target"] for e in sub["edges"]}
        sub["nodes"] = [n for n in sub["nodes"] if n["id"] in connected]
    return {"view": view, **sub, "counts": store.counts(repo.id)}


@router.get("/node/{node_id}")
def node_detail(node_id: str, repo: Repository = Depends(get_ready_repo)):
    store = get_graph_store()
    node = store.get_node(repo.id, node_id)
    if node is None:
        raise NotFound("Node not found")
    g = store.nx_graph(repo.id)

    def brief(n):
        d = g.nodes[n]
        return {"id": n, "name": d["name"], "kind": d["kind"], "file_path": d.get("file_path"),
                "qualified_name": (d.get("props") or {}).get("qualified_name")}
    incoming = [{**e, "node": brief(e["source"])} for e in store.edges_of(repo.id, node_id, "in")]
    outgoing = [{**e, "node": brief(e["target"])} for e in store.edges_of(repo.id, node_id, "out")]
    return {"node": node, "incoming": incoming[:300], "outgoing": outgoing[:300],
            "degree": {"in": len(incoming), "out": len(outgoing)}}


@router.get("/neighbors")
def neighbors(node_id: list[str] = Query(...), direction: Literal["in", "out", "both"] = "both",
              depth: int = Query(1, ge=1, le=5), edge_types: list[str] | None = Query(None),
              node_kinds: list[str] | None = Query(None), limit: int = Query(150, ge=1, le=2000),
              repo: Repository = Depends(get_ready_repo)):
    _validate(node_kinds, edge_types)
    return get_graph_store().neighbors(repo.id, node_id, direction=direction, depth=depth, edge_types=edge_types,
                                       node_kinds=node_kinds, limit=limit)


@router.get("/path")
def shortest_path(source: str, target: str, edge_types: list[str] | None = Query(None), directed: bool = False,
                  max_depth: int = Query(12, ge=1, le=30), repo: Repository = Depends(get_ready_repo)):
    _validate(None, edge_types)
    res = get_graph_store().shortest_path(repo.id, source, target, edge_types=edge_types, directed=directed, max_depth=max_depth)
    if res is None:
        return {"found": False, "nodes": [], "edges": []}
    return {"found": True, **res}


@router.get("/search")
def search_nodes(q: str = Query(..., min_length=1, max_length=200), kinds: list[str] | None = Query(None),
                 limit: int = Query(20, ge=1, le=100), repo: Repository = Depends(get_ready_repo)):
    _validate(kinds, None)
    return {"items": get_graph_store().search(repo.id, q, kinds=kinds, limit=limit)}


@router.get("/analytics")
def analytics(repo: Repository = Depends(get_ready_repo)):
    return compute_analytics(get_graph_store().nx_graph(repo.id))


@router.get("/health")
def health(repo: Repository = Depends(get_ready_repo)):
    return architecture_health(get_graph_store().nx_graph(repo.id))


@router.post("/resync")
def resync(repo: Repository = Depends(get_ready_repo)):
    """Reconcile the Neo4j copy with the SQLite mirror (recovery / backend switch)."""
    store = get_graph_store()
    if isinstance(store, Neo4jGraphStore):
        store.push_to_neo4j(repo.id)
        return {"backend": "neo4j", "resynced": True}
    store.invalidate(repo.id)
    return {"backend": store.backend, "resynced": True}
