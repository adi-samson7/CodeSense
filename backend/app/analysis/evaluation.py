"""RAG Evaluation Lab. Every number here is computed from an actual run; nothing is simulated.

Retrieval metrics are file-level (a question's evidence = expected files) and symbol-level.
Answer metrics need an LLM; LLM-judged scores are labelled with the judge model.
"""
from __future__ import annotations

import json
import logging
import math
import re
import time
from pathlib import Path
from typing import Any

import networkx as nx
from sqlalchemy import select
from starlette.concurrency import run_in_threadpool

from app.database.session import SessionLocal
from app.graph.store import get_graph_store
from app.llm.providers import Message, get_llm
from app.models.entities import EvalQuestion, Repository
from app.rag.context import assemble, validate_citations
from app.retrieval.hybrid import MODES, HybridRetriever

log = logging.getLogger(__name__)
DATASET_DIR = Path(__file__).parent / "datasets"


def builtin_datasets() -> dict[str, dict]:
    out = {}
    for p in DATASET_DIR.glob("*.json"):
        data = json.loads(p.read_text(encoding="utf-8"))
        out[data["name"]] = data
    return out


def seed_builtin_questions() -> None:
    with SessionLocal() as db:
        existing = {(q.dataset, q.question) for q in db.scalars(select(EvalQuestion).where(EvalQuestion.builtin.is_(True)))}
        for name, ds in builtin_datasets().items():
            for q in ds["questions"]:
                if (name, q["question"]) not in existing:
                    db.add(EvalQuestion(repo_id=None, dataset=name, question=q["question"], builtin=True,
                                        expected_files=q["expected_files"], expected_symbols=q.get("expected_symbols", []),
                                        reference_answer=q.get("reference_answer")))
        db.commit()


# ------------------------------------------------------------------ retrieval metrics

def _dedupe(seq: list[str]) -> list[str]:
    seen, out = set(), []
    for x in seq:
        if x not in seen:
            seen.add(x)
            out.append(x)
    return out


def retrieval_metrics(retrieved: list[str], relevant: set[str], k: int) -> dict[str, float | None]:
    if not relevant:
        return {"recall": None, "precision": None, "mrr": None, "ndcg": None}
    top = retrieved[:k]
    hits = [1 if r in relevant else 0 for r in top]
    recall = sum(hits) / len(relevant)
    precision = sum(hits) / k if k else 0.0
    mrr = next((1 / (i + 1) for i, h in enumerate(hits) if h), 0.0)
    dcg = sum(h / math.log2(i + 2) for i, h in enumerate(hits))
    idcg = sum(1 / math.log2(i + 2) for i in range(min(len(relevant), k)))
    return {"recall": round(recall, 3), "precision": round(precision, 3), "mrr": round(mrr, 3),
            "ndcg": round(dcg / idcg, 3) if idcg else 0.0}


def _match_file(expected: str, actual: str) -> bool:
    return actual == expected or actual.endswith("/" + expected) or expected.endswith("/" + actual)


JUDGE_PROMPT = """You are grading an answer about a code repository. Score each criterion from 1 (poor) to 5 (excellent).
- faithfulness: are the answer's claims supported by the CONTEXT?
- answer_relevance: does it address the QUESTION?
- context_relevance: is the CONTEXT relevant to the QUESTION?
Respond with JSON only: {"faithfulness": n, "answer_relevance": n, "context_relevance": n, "unsupported_claims": n_claims_not_supported}"""


async def _judge(llm, question: str, context: str, answer: str) -> dict[str, Any] | None:
    text = await llm.complete(JUDGE_PROMPT, [Message("user", f"QUESTION:\n{question}\n\nCONTEXT:\n{context[:12000]}\n\nANSWER:\n{answer}")],
                              temperature=0.0, max_tokens=200)
    m = re.search(r"\{.*\}", text, re.S)
    if not m:
        return None
    try:
        data = json.loads(m.group(0))
    except json.JSONDecodeError:
        return None
    out = {}
    for k in ("faithfulness", "answer_relevance", "context_relevance"):
        v = data.get(k)
        if isinstance(v, (int, float)):
            out[k] = round((min(max(float(v), 1), 5) - 1) / 4, 3)
    if isinstance(data.get("unsupported_claims"), (int, float)):
        out["unsupported_claims"] = int(data["unsupported_claims"])
    return out


async def run_evaluation(repo_id: str, question_ids: list[str] | None, modes: list[str], k: int = 5,
                         with_answers: bool = False, provider: str | None = None) -> dict[str, Any]:
    modes = [m for m in modes if m in MODES] or list(MODES)
    with SessionLocal() as db:
        repo = db.get(Repository, repo_id)
        q = select(EvalQuestion).where((EvalQuestion.repo_id == repo_id) | (EvalQuestion.repo_id.is_(None)))
        questions = db.scalars(q).all()
        if question_ids:
            questions = [x for x in questions if x.id in set(question_ids)]
    retriever = HybridRetriever(repo)
    llm = None
    llm_error = None
    if with_answers:
        try:
            llm = get_llm("analysis", provider=provider)
        except Exception as exc:
            llm_error = str(getattr(exc, "message", exc))
    results = []
    for qu in questions:
        expected_files = set(qu.expected_files or [])
        expected_syms = set(qu.expected_symbols or [])
        row = {"question_id": qu.id, "question": qu.question, "dataset": qu.dataset, "expected_files": sorted(expected_files),
               "modes": {}}
        for mode in modes:
            t = time.perf_counter()
            res = await run_in_threadpool(retriever.retrieve, qu.question, mode=mode, top_k=max(k, 8), rerank=(mode == "hybrid"))
            latency = (time.perf_counter() - t) * 1000
            files = _dedupe([c.file_path for c in res.chunks])
            # normalise against expected spelling
            norm = []
            for f in files:
                match = next((e for e in expected_files if _match_file(e, f)), None)
                norm.append(match or f)
            syms = _dedupe([c.symbol_name for c in res.chunks if c.symbol_name])
            fm = retrieval_metrics(_dedupe(norm), expected_files, k)
            sm = retrieval_metrics(syms, expected_syms, k) if expected_syms else {}
            relevant_chunks = sum(1 for c in res.chunks[:k] if any(_match_file(e, c.file_path) for e in expected_files))
            entry = {
                "latency_ms": round(latency, 1), "retrieved_chunks": len(res.chunks[:k]), "relevant_chunks": relevant_chunks,
                "graph_depth": res.graph_depth_used, "retrieved_files": files[:k], "file_metrics": fm,
                "symbol_metrics": sm, "strategy": res.strategy.intent, "warnings": res.warnings,
            }
            if llm is not None:
                try:
                    res.chunks = res.chunks[:k]
                    ctx = assemble(repo.name, qu.question, res, char_budget=12000)
                    t2 = time.perf_counter()
                    answer = await llm.complete(ctx.system, [Message("user", ctx.user_block)], max_tokens=700)
                    entry["answer_latency_ms"] = round((time.perf_counter() - t2) * 1000, 1)
                    citations, report = await run_in_threadpool(validate_citations, repo_id, answer, ctx)
                    cited_files = [c["file_path"] for c in citations if c.get("kind") == "source"]
                    entry["answer"] = answer
                    entry["citation_accuracy"] = round(sum(1 for f in cited_files if any(_match_file(e, f) for e in expected_files)) / len(cited_files), 3) if cited_files else 0.0
                    total_markers = len(report["valid_markers"]) + len(report["invalid_markers"])
                    entry["invalid_citation_rate"] = round(len(report["invalid_markers"]) / total_markers, 3) if total_markers else None
                    judged = await _judge(llm, qu.question, ctx.user_block, answer)
                    if judged:
                        entry.update(judged)
                        claims = max(len(re.findall(r"[.!?](\s|$)", answer)), 1)
                        if "unsupported_claims" in judged:
                            entry["unsupported_claim_rate"] = round(min(judged["unsupported_claims"] / claims, 1.0), 3)
                    entry["judge"] = llm.label
                except Exception as exc:
                    entry["answer_error"] = str(getattr(exc, "message", exc))
            row["modes"][mode] = entry
        results.append(row)

    summary: dict[str, Any] = {}
    for mode in modes:
        entries = [r["modes"][mode] for r in results if mode in r["modes"]]

        def avg(getter):
            vals = [v for v in (getter(e) for e in entries) if isinstance(v, (int, float))]
            return round(sum(vals) / len(vals), 3) if vals else None
        summary[mode] = {
            f"recall@{k}": avg(lambda e: e["file_metrics"]["recall"]),
            f"precision@{k}": avg(lambda e: e["file_metrics"]["precision"]),
            "mrr": avg(lambda e: e["file_metrics"]["mrr"]),
            f"ndcg@{k}": avg(lambda e: e["file_metrics"]["ndcg"]),
            f"symbol_recall@{k}": avg(lambda e: (e["symbol_metrics"] or {}).get("recall")),
            "latency_ms": avg(lambda e: e["latency_ms"]),
            "retrieved_chunks": avg(lambda e: e["retrieved_chunks"]),
            "relevant_chunks": avg(lambda e: e["relevant_chunks"]),
            "graph_depth": avg(lambda e: e["graph_depth"]),
            "citation_accuracy": avg(lambda e: e.get("citation_accuracy")),
            "faithfulness": avg(lambda e: e.get("faithfulness")),
            "answer_relevance": avg(lambda e: e.get("answer_relevance")),
            "context_relevance": avg(lambda e: e.get("context_relevance")),
            "unsupported_claim_rate": avg(lambda e: e.get("unsupported_claim_rate")),
            "questions": len(entries),
        }
    return {"k": k, "modes": modes, "results": results, "summary": summary, "with_answers": with_answers,
            "llm": llm.label if llm else None, "llm_error": llm_error, "question_count": len(results)}


# ------------------------------------------------------------------ graph metrics

def _resolve_spec(g: nx.MultiDiGraph, spec: str) -> set[str]:
    name, _, file_hint = spec.partition("@")
    out = set()
    for n, d in g.nodes(data=True):
        if d["kind"] in {"Directory", "Repository", "Module", "ExternalDependency", "Import"}:
            continue
        q = (d.get("props") or {}).get("qualified_name") or d["name"]
        if q == name or (("." not in name) and d["name"] == name and q.split(".")[-1] == name and q.count(".") == 0):
            if file_hint and d.get("file_path") != file_hint:
                continue
            out.add(n)
    return out


def graph_metrics(repo_id: str, dataset: str) -> dict[str, Any]:
    ds = builtin_datasets().get(dataset)
    if not ds or "graph_ground_truth" not in ds:
        return {"error": f"Dataset '{dataset}' has no graph ground truth"}
    gt = ds["graph_ground_truth"]
    g = get_graph_store().nx_graph(repo_id)
    callable_kinds = {"Function", "Method", "Test"}

    expected = []
    for src, etype, tgt in gt["edges"]:
        expected.append((frozenset(_resolve_spec(g, src)), etype, frozenset(_resolve_spec(g, tgt)), f"{src} {etype} {tgt}"))
    gt_types = {e[1] for e in expected}
    sources = set().union(*(e[0] for e in expected)) if expected else set()

    def has(srcs, etype, tgts):
        return any(any(d["type"] == etype for d in (g.get_edge_data(s, t) or {}).values()) for s in srcs for t in tgts)

    found = [e for e in expected if e[0] and e[2] and has(e[0], e[1], e[2])]
    missing = [e[3] for e in expected if e not in found]
    # extracted edges in the closed set: from ground-truth sources, of ground-truth types, to code symbols
    extracted = []
    for s in sources:
        for _, t, d in g.out_edges(s, data=True):
            if d["type"] not in gt_types:
                continue
            if d["type"] == "CALLS" and g.nodes[t]["kind"] not in callable_kinds:
                continue
            extracted.append((s, d["type"], t, d.get("resolution")))
    true_pairs = {(s, et, t) for e in expected for s in e[0] for t in e[2] for et in [e[1]]}
    tp = [x for x in extracted if (x[0], x[1], x[2]) in true_pairs]
    fp = [f"{(g.nodes[x[0]].get('props') or {}).get('qualified_name') or g.nodes[x[0]]['name']} {x[1]} {(g.nodes[x[2]].get('props') or {}).get('qualified_name') or g.nodes[x[2]]['name']} ({x[3]})"
          for x in extracted if (x[0], x[1], x[2]) not in true_pairs]

    calls = [e for e in expected if e[1] == "CALLS"]
    correct = 0
    misresolved = []
    for srcs, _, tgts, label in calls:
        tname = label.split(" CALLS ")[1].split("@")[0].split(".")[-1]
        outs = {t for s in srcs for _, t, d in g.out_edges(s, data=True) if d["type"] == "CALLS" and g.nodes[t]["name"] == tname}
        if outs & set(tgts):
            correct += 1
        elif outs:
            misresolved.append(label)

    entities = gt.get("entities", [])
    ent_found = [e for e in entities if _resolve_spec(g, e) or any(d["name"] == e for _, d in g.nodes(data=True))]

    flow = nx.DiGraph()
    for u, v, d in g.edges(data=True):
        if d["type"] in {"CALLS", "REFERENCES", "READS_FROM", "WRITES_TO"}:
            flow.add_edge(u, v)
        elif d["type"] == "HANDLES":
            flow.add_edge(v, u)  # endpoint → handler
    path_results = []
    for src, dst in gt.get("paths", []):
        ok = any(nx.has_path(flow, s, t) for s in _resolve_spec(g, src) for t in _resolve_spec(g, dst) if s in flow and t in flow)
        path_results.append({"from": src, "to": dst, "found": ok})

    return {
        "dataset": dataset,
        "relationship_precision": round(len(tp) / len(extracted), 3) if extracted else None,
        "relationship_recall": round(len(found) / len(expected), 3) if expected else None,
        "function_resolution_accuracy": round(correct / len(calls), 3) if calls else None,
        "dependency_path_accuracy": round(sum(p["found"] for p in path_results) / len(path_results), 3) if path_results else None,
        "entity_extraction_accuracy": round(len(ent_found) / len(entities), 3) if entities else None,
        "missing_edges": missing, "unexpected_edges": fp[:50], "misresolved_calls": misresolved,
        "paths": path_results, "expected_edge_count": len(expected), "extracted_edge_count": len(extracted),
        "note": "Precision is measured on a closed set: edges leaving ground-truth source symbols with ground-truth edge types.",
    }
