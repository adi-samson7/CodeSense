"""Hybrid GraphRAG retrieval.

question → classify → (vector ∥ keyword) → graph traversal seeded by named symbols and the
best lexical/semantic hits → Reciprocal Rank Fusion → cross-encoder rerank → top-k chunks
plus *graph facts* (extracted relationships with their resolution confidence).
"""
from __future__ import annotations

import logging
import re
import time
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from concurrent.futures import TimeoutError as FutureTimeout
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select

from app.core.app_settings import get_section
from app.core.config import get_settings
from app.database.session import SessionLocal
from app.graph.store import get_graph_store
from app.models.entities import CodeChunk, Repository
from app.retrieval import bm25, embeddings, vector_store
from app.retrieval.bm25 import STOP, stem, tokenize
from app.retrieval.classifier import Strategy, classify

log = logging.getLogger(__name__)
_pool = ThreadPoolExecutor(max_workers=6, thread_name_prefix="retrieval")

MODES = ("hybrid", "vector", "keyword", "graph")
RERANK_DEPTH = 12  # cross-encoder cost is linear in passages; CPU-friendly default
RERANK_WEIGHT = 0.7
SYMBOL_KINDS = ["Function", "Method", "Class", "Interface", "DatabaseModel", "Test", "ApiEndpoint", "Variable", "File"]


@dataclass
class RetrievedChunk:
    id: str
    file_path: str
    start_line: int
    end_line: int
    language: str | None
    symbol_name: str | None
    symbol_type: str
    parent_symbol: str | None
    symbol_id: str | None
    content: str
    score: float = 0.0
    ranks: dict[str, int] = field(default_factory=dict)
    rerank_score: float | None = None
    graph_reason: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {k: getattr(self, k) for k in self.__dataclass_fields__}


@dataclass
class RetrievalResult:
    question: str
    mode: str
    strategy: Strategy
    chunks: list[RetrievedChunk]
    graph_facts: list[dict[str, Any]]
    seeds: list[dict[str, Any]]
    timings_ms: dict[str, float]
    warnings: list[str]
    candidate_counts: dict[str, int]
    graph_depth_used: int = 0

    def as_dict(self) -> dict[str, Any]:
        return {
            "question": self.question, "mode": self.mode, "strategy": self.strategy.as_dict(),
            "chunks": [c.as_dict() for c in self.chunks], "graph_facts": self.graph_facts, "seeds": self.seeds,
            "timings_ms": self.timings_ms, "warnings": self.warnings, "candidate_counts": self.candidate_counts,
            "graph_depth_used": self.graph_depth_used,
        }


def _load_chunks(repo_id: str, ids: list[str]) -> dict[str, CodeChunk]:
    if not ids:
        return {}
    with SessionLocal() as db:
        rows = db.scalars(select(CodeChunk).where(CodeChunk.repo_id == repo_id, CodeChunk.id.in_(ids))).all()
    return {r.id: r for r in rows}


def _chunks_for_nodes(repo_id: str, nodes: list[dict]) -> dict[str, str]:
    """Map graph node id → best chunk id."""
    sym_ids = [n["id"] for n in nodes]
    files = {n["file_path"] for n in nodes if n.get("file_path")}
    out: dict[str, str] = {}
    with SessionLocal() as db:
        if sym_ids:
            for r in db.execute(select(CodeChunk.id, CodeChunk.symbol_id, CodeChunk.start_line)
                                .where(CodeChunk.repo_id == repo_id, CodeChunk.symbol_id.in_(sym_ids))
                                .order_by(CodeChunk.start_line)):
                out.setdefault(r.symbol_id, r.id)
        missing = [n for n in nodes if n["id"] not in out and n.get("file_path")]
        if missing and files:
            rows = db.execute(select(CodeChunk.id, CodeChunk.file_path, CodeChunk.start_line, CodeChunk.end_line,
                                     CodeChunk.symbol_type)
                              .where(CodeChunk.repo_id == repo_id, CodeChunk.file_path.in_(list(files)))).all()
            by_file: dict[str, list] = {}
            for r in rows:
                by_file.setdefault(r.file_path, []).append(r)
            for n in missing:
                cands = by_file.get(n["file_path"], [])
                line = (n.get("props") or {}).get("start_line")
                hit = None
                if line:
                    hit = next((r for r in cands if r.start_line <= line <= r.end_line), None)
                if hit is None and n["kind"] == "File":
                    hit = next((r for r in cands if r.symbol_type == "module"), None) or (cands[0] if cands else None)
                if hit is not None:
                    out[n["id"]] = hit.id
    return out


def _node_label(n: dict) -> str:
    props = n.get("props") or {}
    return props.get("qualified_name") or n.get("name") or n["id"]


class HybridRetriever:
    def __init__(self, repo: Repository):
        self.repo = repo
        self.store = get_graph_store()
        self.rcfg = get_section("retrieval")
        self.mcfg = get_section("models")
        self.settings = get_settings()

    # -------------------------------------------------------------- components
    def _vector(self, question: str, limit: int, filters: dict | None) -> list[tuple[str, float]]:
        model = (self.repo.stats or {}).get("embedding_model") or self.mcfg["embedding_model"]
        vec = embeddings.embed_query(model, question)
        return vector_store.search(self.repo.id, vec, limit, filters)

    def _keyword(self, question: str, limit: int, filters: dict | None) -> list[tuple[str, float]]:
        index = bm25.get_index(self.repo.id, self.repo.index_version)
        return index.search(question, limit, filters)

    def _seeds(self, strategy: Strategy, question: str, anchor_chunks: list[str]) -> list[dict]:
        seeds: dict[str, dict] = {}
        for ent in strategy.entities:
            name = ent.split(".")[-1]
            hits = self.store.search(self.repo.id, name, kinds=SYMBOL_KINDS, limit=6)
            exact = [h for h in hits if h["name"] == name or (h.get("props") or {}).get("qualified_name") == ent]
            for h in (exact or hits[:1])[:3]:
                seeds[h["id"]] = {**h, "seed_reason": f"named in question: {ent}"}
        if strategy.intent == "api" or "api" in strategy.secondary:
            for h in self.store.subgraph(self.repo.id, node_kinds=["ApiEndpoint"], edge_types=[], limit=12)["nodes"]:
                seeds.setdefault(h["id"], {**h, "seed_reason": "API endpoint"})
        if strategy.intent == "database":
            for h in self.store.subgraph(self.repo.id, node_kinds=["DatabaseModel", "DatabaseTable"], edge_types=[], limit=10)["nodes"]:
                seeds.setdefault(h["id"], {**h, "seed_reason": "database model"})
        if anchor_chunks and len(seeds) < 3:
            anchors = _load_chunks(self.repo.id, anchor_chunks[:4])
            ids = [anchors[c].symbol_id for c in anchor_chunks[:4] if c in anchors and anchors[c].symbol_id]
            for n in self.store.get_nodes(self.repo.id, ids)[:3]:
                seeds.setdefault(n["id"], {**n, "seed_reason": "top lexical/semantic match (multi-hop anchor)"})
        if len(seeds) < 2:
            # match question words to symbol names: exact, then shared prefix stem
            # (authentication ~ authenticate); callables/classes only, at most 3 per question
            words = [w for w in re.findall(r"[A-Za-z_]\w{3,}", question) if w.lower() not in STOP]
            added = 0
            for w in words:
                if added >= 3:
                    break
                ws = stem(w)
                for h in self.store.search(self.repo.id, w[:6], kinds=["Function", "Method", "Class", "Interface", "DatabaseModel", "ApiEndpoint"], limit=12):
                    name_tokens = [t for t in tokenize(h["name"]) if not t.startswith("~")]
                    if h["name"].lower() == w.lower() or (len(ws) >= 5 and any(stem(t) == ws for t in name_tokens)):
                        if h["id"] not in seeds:
                            seeds[h["id"]] = {**h, "seed_reason": f"name matches '{w}'"}
                            added += 1
                        if added >= 3:
                            break
        return list(seeds.values())[:10]

    def _graph(self, strategy: Strategy, seeds: list[dict]) -> tuple[list[tuple[str, float]], list[dict], int, dict[str, str]]:
        if not seeds:
            return [], [], 0, {}
        hops = max(1, min(int(strategy.graph_depth or self.rcfg.get("graph_hops", 2)), 4))
        seed_ids = [s["id"] for s in seeds]
        sub = self.store.neighbors(self.repo.id, seed_ids, direction=strategy.graph_direction, depth=hops,
                                   edge_types=strategy.graph_edges or None, limit=80)
        nodes = {n["id"]: n for n in sub["nodes"]}
        # BFS distances over the returned edges
        adj: dict[str, list[str]] = {}
        for e in sub["edges"]:
            adj.setdefault(e["source"], []).append(e["target"])
            adj.setdefault(e["target"], []).append(e["source"])
        dist = {s: 0 for s in seed_ids if s in nodes}
        q = deque(dist)
        while q:
            cur = q.popleft()
            for nxt in adj.get(cur, []):
                if nxt not in dist:
                    dist[nxt] = dist[cur] + 1
                    q.append(nxt)
        ordered = sorted((n for n in nodes.values() if n["kind"] not in {"Directory", "Repository", "ExternalDependency", "Import"}),
                         key=lambda n: (dist.get(n["id"], 99), -(1 if n["kind"] in strategy.node_kinds else 0)))
        node_to_chunk = _chunks_for_nodes(self.repo.id, ordered[:40])
        ranked: list[tuple[str, float]] = []
        reasons: dict[str, str] = {}
        seen = set()
        for n in ordered:
            cid = node_to_chunk.get(n["id"])
            if cid and cid not in seen:
                seen.add(cid)
                d = dist.get(n["id"], hops)
                ranked.append((cid, 1.0 / (1 + d)))
                reasons[cid] = "seed symbol" if d == 0 else f"{d} hop(s) from {', '.join(_node_label(s) for s in seeds[:2])}"
        # graph facts: edges with readable endpoints, seed-touching first
        facts = []
        for e in sorted(sub["edges"], key=lambda e: (0 if e["source"] in dist and dist[e["source"]] == 0 or e["target"] in dist and dist[e["target"]] == 0 else 1, -(e.get("confidence") or 0))):
            s, t = nodes.get(e["source"]), nodes.get(e["target"])
            if not s or not t or e["type"] in {"CONTAINS"}:
                continue
            facts.append({
                "source": _node_label(s), "source_kind": s["kind"], "source_id": s["id"],
                "type": e["type"], "target": _node_label(t), "target_kind": t["kind"], "target_id": t["id"],
                "file_path": e.get("file_path"), "line": e.get("line"), "resolution": e.get("resolution"),
                "confidence": e.get("confidence"),
            })
            if len(facts) >= 40:
                break
        max_depth = max(dist.values()) if dist else 0
        return ranked, facts, max_depth, reasons

    # -------------------------------------------------------------- orchestration
    def retrieve(self, question: str, *, mode: str = "hybrid", top_k: int | None = None,
                 filters: dict | None = None, rerank: bool | None = None, strategy: Strategy | None = None) -> RetrievalResult:
        if mode not in MODES:
            mode = "hybrid"
        top_k = top_k or int(self.rcfg.get("top_k", 8))
        n_cand = int(self.rcfg.get("candidates", 30))
        timeout = self.settings.retrieval_timeout_seconds
        warnings: list[str] = []
        timings: dict[str, float] = {}

        def known(name: str) -> bool:
            return any(h["name"] == name for h in self.store.search(self.repo.id, name, kinds=SYMBOL_KINDS, limit=3))

        t0 = time.perf_counter()
        strategy = strategy or classify(question, known_symbol=known)
        timings["classify"] = (time.perf_counter() - t0) * 1000

        lists: dict[str, list[tuple[str, float]]] = {}
        futures = {}
        if mode in {"hybrid", "vector"}:
            futures["vector"] = _pool.submit(self._timed, "vector", self._vector, question, n_cand, filters)
        if mode in {"hybrid", "keyword"}:
            futures["keyword"] = _pool.submit(self._timed, "keyword", self._keyword, question, n_cand, filters)
        for name, fut in futures.items():
            try:
                res, ms = fut.result(timeout=timeout)
                lists[name] = res
                timings[name] = ms
            except FutureTimeout:
                warnings.append(f"{name} retrieval timed out")
            except embeddings.ModelUnavailable as exc:
                warnings.append(f"Vector search unavailable: {exc}")
            except Exception as exc:
                log.exception("%s retrieval failed", name)
                warnings.append(f"{name} retrieval failed: {exc}")

        facts: list[dict] = []
        seeds: list[dict] = []
        reasons: dict[str, str] = {}
        depth_used = 0
        if mode in {"hybrid", "graph"}:
            t1 = time.perf_counter()
            try:
                anchors = []
                for name in ("keyword", "vector"):
                    anchors += [cid for cid, _ in lists.get(name, [])[:3]]
                seeds = self._seeds(strategy, question, anchors if mode == "hybrid" else [])
                ranked, facts, depth_used, reasons = self._graph(strategy, seeds)
                lists["graph"] = ranked
            except Exception as exc:
                log.exception("graph retrieval failed")
                warnings.append(f"graph retrieval failed: {exc}")
            timings["graph"] = (time.perf_counter() - t1) * 1000

        # Reciprocal Rank Fusion
        k = int(self.rcfg.get("rrf_k", 60))
        fused: dict[str, float] = {}
        ranks: dict[str, dict[str, int]] = {}
        for name, items in lists.items():
            w = strategy.weights.get(name, 1.0) if mode == "hybrid" else 1.0
            for rank, (cid, _score) in enumerate(items, 1):
                fused[cid] = fused.get(cid, 0.0) + w / (k + rank)
                ranks.setdefault(cid, {})[name] = rank
        ordered = sorted(fused, key=lambda c: -fused[c])[: max(n_cand, top_k)]
        rows = _load_chunks(self.repo.id, ordered)
        cands = [RetrievedChunk(
            id=c, file_path=rows[c].file_path, start_line=rows[c].start_line, end_line=rows[c].end_line,
            language=rows[c].language, symbol_name=rows[c].symbol_name, symbol_type=rows[c].symbol_type,
            parent_symbol=rows[c].parent_symbol, symbol_id=rows[c].symbol_id, content=rows[c].content,
            score=round(fused[c], 5), ranks=ranks.get(c, {}), graph_reason=reasons.get(c),
        ) for c in ordered if c in rows]

        use_rerank = self.mcfg.get("reranker_enabled", True) if rerank is None else rerank
        if use_rerank and len(cands) > 1 and mode == "hybrid":
            t2 = time.perf_counter()
            head = cands[:RERANK_DEPTH]
            try:
                fut = _pool.submit(embeddings.rerank, self.mcfg["reranker_model"], question,
                                   [f"{c.file_path} {c.symbol_name or ''}\n{c.content[:900]}" for c in head])
                scores = fut.result(timeout=timeout)
                for c, s in zip(head, scores):
                    c.rerank_score = round(s, 4)
                # The cross-encoder is one more ranked list fused with RRF, not an override: general
                # rerankers are weakly calibrated on source code, and verified graph evidence must not be
                # discarded because a text model scored it low.
                by_rr = sorted(head, key=lambda c: -(c.rerank_score or 0))
                rr_rank = {c.id: i for i, c in enumerate(by_rr, 1)}
                for i, c in enumerate(head, 1):
                    c.score = round(1.0 / (k + i) + RERANK_WEIGHT / (k + rr_rank[c.id]), 5)
                    c.ranks["rerank"] = rr_rank[c.id]
                head.sort(key=lambda c: -c.score)
                cands = head + cands[RERANK_DEPTH:]
            except FutureTimeout:
                warnings.append("reranker timed out; using fused order")
            except embeddings.ModelUnavailable as exc:
                warnings.append(f"Reranker unavailable: {exc}")
            except Exception as exc:
                warnings.append(f"Reranker failed: {exc}")
            timings["rerank"] = (time.perf_counter() - t2) * 1000

        timings["total"] = (time.perf_counter() - t0) * 1000
        return RetrievalResult(
            question=question, mode=mode, strategy=strategy, chunks=cands[:top_k], graph_facts=facts,
            seeds=[{"id": s["id"], "name": _node_label(s), "kind": s["kind"], "reason": s.get("seed_reason")} for s in seeds],
            timings_ms={k: round(v, 1) for k, v in timings.items()}, warnings=warnings,
            candidate_counts={k: len(v) for k, v in lists.items()}, graph_depth_used=depth_used,
        )

    @staticmethod
    def _timed(_name, fn, *args):
        t = time.perf_counter()
        res = fn(*args)
        return res, (time.perf_counter() - t) * 1000
