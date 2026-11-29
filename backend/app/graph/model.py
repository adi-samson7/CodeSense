"""Graph vocabulary and stable identifiers."""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Any

NODE_KINDS = {
    "Repository", "Directory", "File", "Module", "Package", "Function", "Method", "Class",
    "Interface", "Variable", "Import", "ApiEndpoint", "DatabaseModel", "DatabaseTable", "Test",
    "ExternalDependency",
}
EDGE_TYPES = {
    "CONTAINS", "IMPORTS", "CALLS", "DEFINES", "EXTENDS", "IMPLEMENTS", "USES", "EXPORTS",
    "DEPENDS_ON", "READS_FROM", "WRITES_TO", "EXPOSES", "HANDLES", "TESTS", "REFERENCES",
}
SYMBOL_KIND_TO_NODE = {
    "function": "Function", "method": "Method", "class": "Class", "interface": "Interface",
    "db_model": "DatabaseModel", "schema": "Class", "test_class": "Class", "test": "Test",
    "endpoint": "Function", "variable": "Variable", "config": "Variable", "table": "DatabaseTable",
    "module": "Package",
}
CALLABLE_KINDS = {"Function", "Method", "Test"}
TYPE_KINDS = {"Class", "Interface", "DatabaseModel"}

CONFIDENCE = {"exact": 1.0, "qualified": 0.9, "heuristic": 0.5, "unresolved": 0.0}


def stable_id(repo_id: str, kind: str, key: str) -> str:
    return hashlib.sha1(f"{repo_id}|{kind}|{key}".encode()).hexdigest()[:32]


@dataclass
class Node:
    id: str
    kind: str
    name: str
    file_path: str | None = None
    props: dict[str, Any] = field(default_factory=dict)

    def as_dict(self) -> dict[str, Any]:
        return {"id": self.id, "kind": self.kind, "name": self.name, "file_path": self.file_path, "props": self.props}


@dataclass
class Edge:
    source: str
    target: str
    type: str
    file_path: str | None = None
    line: int | None = None
    resolution: str = "exact"
    method: str = "ast"
    props: dict[str, Any] = field(default_factory=dict)

    @property
    def confidence(self) -> float:
        return CONFIDENCE.get(self.resolution, 1.0)

    def edge_id(self, repo_id: str) -> str:
        return hashlib.sha1(f"{repo_id}|{self.source}|{self.type}|{self.target}".encode()).hexdigest()[:32]

    def as_dict(self, repo_id: str) -> dict[str, Any]:
        return {
            "id": self.edge_id(repo_id), "source": self.source, "target": self.target, "type": self.type,
            "file_path": self.file_path, "line": self.line, "confidence": self.confidence,
            "resolution": self.resolution, "method": self.method, "props": self.props,
        }


@dataclass
class GraphData:
    nodes: dict[str, Node] = field(default_factory=dict)
    edges: dict[tuple[str, str, str], Edge] = field(default_factory=dict)

    def add_node(self, node: Node) -> Node:
        existing = self.nodes.get(node.id)
        if existing is None:
            self.nodes[node.id] = node
            return node
        existing.props.update({k: v for k, v in node.props.items() if v is not None})
        return existing

    def add_edge(self, edge: Edge) -> None:
        if edge.source == edge.target and edge.type not in {"CALLS"}:
            return
        key = (edge.source, edge.type, edge.target)
        existing = self.edges.get(key)
        if existing is None:
            edge.props.setdefault("count", 1)
            self.edges[key] = edge
            return
        existing.props["count"] = existing.props.get("count", 1) + 1
        # keep the most confident resolution and earliest line
        if edge.confidence > existing.confidence:
            existing.resolution = edge.resolution
        if edge.line and (existing.line is None or edge.line < existing.line):
            existing.line = edge.line
