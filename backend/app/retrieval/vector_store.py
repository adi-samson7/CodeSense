"""Qdrant vector storage. One collection per repository guarantees isolation."""
from __future__ import annotations

import logging
import threading
import uuid
from typing import Any

from app.core.config import get_settings

log = logging.getLogger(__name__)

_client = None
_lock = threading.Lock()


def collection_name(repo_id: str) -> str:
    return f"codesense_{repo_id}"


def get_client():
    global _client
    with _lock:
        if _client is None:
            from qdrant_client import QdrantClient

            s = get_settings()
            if s.qdrant_url:
                _client = QdrantClient(url=s.qdrant_url, api_key=s.qdrant_api_key, timeout=30)
            else:
                path = s.embeddings_dir / "qdrant"
                path.mkdir(parents=True, exist_ok=True)
                _client = QdrantClient(path=str(path))
        return _client


def _point_id(chunk_id: str) -> str:
    return str(uuid.UUID(hex=chunk_id[:32].ljust(32, "0")))


def ensure_collection(repo_id: str, dim: int) -> None:
    from qdrant_client import models

    client = get_client()
    name = collection_name(repo_id)
    if client.collection_exists(name):
        info = client.get_collection(name)
        size = info.config.params.vectors.size  # type: ignore[union-attr]
        if size == dim:
            return
        log.warning("Embedding dimension changed for %s (%s -> %s); recreating collection", name, size, dim)
        client.delete_collection(name)
    client.create_collection(name, vectors_config=models.VectorParams(size=dim, distance=models.Distance.COSINE))
    if get_settings().qdrant_url:  # payload indexes only matter on a Qdrant server
        for field_name in ("file_path", "language", "symbol_type", "repo_id"):
            client.create_payload_index(name, field_name, models.PayloadSchemaType.KEYWORD)


def upsert(repo_id: str, items: list[tuple[str, list[float], dict[str, Any]]]) -> None:
    from qdrant_client import models

    if not items:
        return
    client = get_client()
    points = [models.PointStruct(id=_point_id(cid), vector=vec, payload={**payload, "chunk_id": cid, "repo_id": repo_id})
              for cid, vec, payload in items]
    client.upsert(collection_name(repo_id), points=points, wait=True)


def delete_files(repo_id: str, file_paths: list[str]) -> None:
    from qdrant_client import models

    client = get_client()
    name = collection_name(repo_id)
    if not file_paths or not client.collection_exists(name):
        return
    for i in range(0, len(file_paths), 200):
        client.delete(name, points_selector=models.FilterSelector(filter=models.Filter(
            must=[models.FieldCondition(key="file_path", match=models.MatchAny(any=file_paths[i : i + 200]))]
        )), wait=True)


def delete_collection(repo_id: str) -> None:
    client = get_client()
    name = collection_name(repo_id)
    if client.collection_exists(name):
        client.delete_collection(name)


def count(repo_id: str) -> int:
    client = get_client()
    name = collection_name(repo_id)
    if not client.collection_exists(name):
        return 0
    return client.count(name, exact=True).count


def search(repo_id: str, vector: list[float], limit: int, filters: dict[str, Any] | None = None) -> list[tuple[str, float]]:
    from qdrant_client import models

    client = get_client()
    name = collection_name(repo_id)
    if not client.collection_exists(name):
        return []
    must = [models.FieldCondition(key="repo_id", match=models.MatchValue(value=repo_id))]
    for key in ("language", "symbol_type"):
        vals = (filters or {}).get(key)
        if vals:
            must.append(models.FieldCondition(key=key, match=models.MatchAny(any=list(vals))))
    res = client.query_points(name, query=vector, limit=limit, query_filter=models.Filter(must=must), with_payload=True)
    out = []
    prefix = (filters or {}).get("path_prefix")
    for p in res.points:
        payload = p.payload or {}
        if prefix and not str(payload.get("file_path", "")).startswith(prefix):
            continue
        out.append((payload["chunk_id"], float(p.score)))
    return out


def health() -> dict[str, Any]:
    client = get_client()
    client.get_collections()
    s = get_settings()
    return {"status": "ok", "mode": "server" if s.qdrant_url else "embedded"}
