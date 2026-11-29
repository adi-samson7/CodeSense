"""Local embedding and reranking models (sentence-transformers). Loaded lazily, cached per name."""
from __future__ import annotations

import logging
import threading
from typing import Sequence

log = logging.getLogger(__name__)

_models: dict[str, object] = {}
_errors: dict[str, str] = {}
_lock = threading.Lock()

BGE_QUERY_PREFIX = "Represent this sentence for searching relevant passages: "


class ModelUnavailable(RuntimeError):
    pass


def _load(name: str, kind: str):
    key = f"{kind}:{name}"
    with _lock:
        if key in _models:
            return _models[key]
        try:
            if kind == "embed":
                from sentence_transformers import SentenceTransformer

                model = SentenceTransformer(name, device="cpu")
            else:
                from sentence_transformers import CrossEncoder

                model = CrossEncoder(name, device="cpu", max_length=512)
        except Exception as exc:
            _errors[key] = f"{type(exc).__name__}: {exc}"
            log.error("Failed to load %s model %s: %s", kind, name, exc)
            raise ModelUnavailable(f"Could not load {kind} model '{name}': {exc}") from exc
        _models[key] = model
        _errors.pop(key, None)
        return model


def is_loaded(name: str, kind: str = "embed") -> bool:
    return f"{kind}:{name}" in _models


def last_error(name: str, kind: str = "embed") -> str | None:
    return _errors.get(f"{kind}:{name}")


def embed_documents(name: str, texts: Sequence[str], batch_size: int = 32) -> list[list[float]]:
    model = _load(name, "embed")
    vecs = model.encode(list(texts), batch_size=batch_size, normalize_embeddings=True, show_progress_bar=False)
    return [v.tolist() for v in vecs]


def embed_query(name: str, text: str) -> list[float]:
    model = _load(name, "embed")
    prefix = BGE_QUERY_PREFIX if "bge" in name.lower() and "m3" not in name.lower() else ""
    return model.encode([prefix + text], normalize_embeddings=True, show_progress_bar=False)[0].tolist()


def embedding_dimension(name: str) -> int:
    model = _load(name, "embed")
    getter = getattr(model, "get_embedding_dimension", None) or getattr(model, "get_sentence_embedding_dimension")
    return int(getter())


def rerank(name: str, query: str, passages: Sequence[str]) -> list[float]:
    model = _load(name, "rerank")
    scores = model.predict([(query, p) for p in passages], show_progress_bar=False)
    return [float(s) for s in scores]
