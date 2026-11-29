"""BM25 keyword retrieval with code-aware tokenisation (camelCase / snake_case splitting)."""
from __future__ import annotations

import math
import re
import threading
from collections import Counter
from dataclasses import dataclass, field

from sqlalchemy import select

from app.database.session import SessionLocal
from app.models.entities import CodeChunk

TOKEN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*|\d+")
CAMEL = re.compile(r"[A-Z]+(?=[A-Z][a-z])|[A-Z]?[a-z]+|[A-Z]+|\d+")
STOP = {
    "the", "a", "an", "and", "or", "of", "to", "in", "is", "it", "for", "on", "with", "as", "by", "be",
    "this", "that", "what", "where", "how", "does", "do", "which", "are", "from", "at", "if", "when",
    "self", "return", "def", "function", "const", "let", "var", "import", "export", "public", "private",
    "class", "new", "none", "null", "true", "false", "i", "me", "my", "show", "find", "explain", "code",
}


def stem(word: str) -> str:
    """Crude prefix stem so authenticate/authentication/authenticated share a feature."""
    w = word.lower()
    if len(w) > 4 and w.endswith("s") and not w.endswith("ss"):
        w = w[:-1]
    return w[:6]


def tokenize(text: str) -> list[str]:
    out: list[str] = []
    for tok in TOKEN.findall(text):
        low = tok.lower()
        parts = [p.lower() for piece in tok.split("_") if piece for p in CAMEL.findall(piece)]
        words = [low] + (parts if len(parts) > 1 else [])
        for w in words:
            if w in STOP or len(w) <= 1:
                continue
            out.append(w)
            if len(w) > 6 and not w.isdigit():
                out.append("~" + stem(w))  # prefix feature; exact matches still score higher
    return out


@dataclass
class _Index:
    ids: list[str] = field(default_factory=list)
    tfs: list[Counter] = field(default_factory=list)
    lengths: list[int] = field(default_factory=list)
    df: Counter = field(default_factory=Counter)
    avgdl: float = 0.0
    meta: list[dict] = field(default_factory=list)


class BM25Index:
    k1 = 1.5
    b = 0.75

    def __init__(self, docs: list[tuple[str, str, dict]]):
        idx = _Index()
        for cid, text, meta in docs:
            toks = tokenize(text)
            tf = Counter(toks)
            idx.ids.append(cid)
            idx.tfs.append(tf)
            idx.lengths.append(len(toks))
            idx.meta.append(meta)
            idx.df.update(tf.keys())
        idx.avgdl = (sum(idx.lengths) / len(idx.lengths)) if idx.lengths else 0.0
        self.idx = idx
        self.n = len(idx.ids)

    def search(self, query: str, limit: int = 20, filters: dict | None = None) -> list[tuple[str, float]]:
        q = tokenize(query)
        if not q or not self.n:
            return []
        idx = self.idx
        scores: list[tuple[float, int]] = []
        qset = Counter(q)
        for i, tf in enumerate(idx.tfs):
            if filters and not _match(idx.meta[i], filters):
                continue
            s = 0.0
            dl = idx.lengths[i] or 1
            for term, qtf in qset.items():
                f = tf.get(term)
                if not f:
                    continue
                df = idx.df[term]
                idf = math.log(1 + (self.n - df + 0.5) / (df + 0.5))
                s += idf * (f * (self.k1 + 1)) / (f + self.k1 * (1 - self.b + self.b * dl / (idx.avgdl or 1)))
            # boost exact symbol-name hits
            name = (idx.meta[i].get("symbol_name") or "").lower()
            if name and name in {t for t in q}:
                s *= 1.6
            if s > 0:
                scores.append((s, i))
        scores.sort(key=lambda x: -x[0])
        return [(idx.ids[i], s) for s, i in scores[:limit]]


def _match(meta: dict, filters: dict) -> bool:
    if filters.get("language") and meta.get("language") not in filters["language"]:
        return False
    if filters.get("symbol_type") and meta.get("symbol_type") not in filters["symbol_type"]:
        return False
    if filters.get("path_prefix") and not str(meta.get("file_path", "")).startswith(filters["path_prefix"]):
        return False
    return True


_cache: dict[str, tuple[int, BM25Index]] = {}
_lock = threading.Lock()


def get_index(repo_id: str, version: int) -> BM25Index:
    with _lock:
        hit = _cache.get(repo_id)
        if hit and hit[0] == version:
            return hit[1]
    with SessionLocal() as db:
        rows = db.execute(select(CodeChunk.id, CodeChunk.file_path, CodeChunk.symbol_name, CodeChunk.parent_symbol,
                                 CodeChunk.content, CodeChunk.language, CodeChunk.symbol_type)
                          .where(CodeChunk.repo_id == repo_id)).all()
    docs = []
    for r in rows:
        text = f"{r.file_path} {r.symbol_name or ''} {r.parent_symbol or ''} {r.content}"
        docs.append((r.id, text, {"file_path": r.file_path, "language": r.language, "symbol_type": r.symbol_type,
                                  "symbol_name": r.symbol_name}))
    index = BM25Index(docs)
    with _lock:
        _cache[repo_id] = (version, index)
    return index


def invalidate(repo_id: str) -> None:
    with _lock:
        _cache.pop(repo_id, None)
