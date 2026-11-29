from __future__ import annotations

import json
from typing import Literal

from fastapi import APIRouter, Depends, Query
from fastapi.responses import PlainTextResponse, StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.analysis import bug as bug_mod
from app.analysis.docs import NARRATIVE_PROMPTS, generate_reference_docs, to_markdown
from app.analysis.evaluation import builtin_datasets, graph_metrics, run_evaluation
from app.analysis.flow import find_entry_points, trace_flow
from app.analysis.impact import analyze_impact
from app.api.deps import get_ready_repo
from app.core.app_settings import CLOUD_PROVIDERS
from app.core.errors import AppError, NotFound
from app.database.session import SessionLocal, get_db
from app.graph.analytics import architecture_health
from app.graph.store import get_graph_store
from app.llm.providers import get_llm
from app.models.entities import AnalysisReport, CodeChunk, EvalQuestion, EvalRun, Repository
from app.rag.context import AssembledContext, assemble
from app.rag.streaming import stream_grounded
from app.retrieval.classifier import PLANS, Strategy
from app.retrieval.hybrid import HybridRetriever, RetrievalResult, RetrievedChunk

router = APIRouter(prefix="/api/repositories/{repo_id}", tags=["analysis"])
SSE_HEADERS = {"Cache-Control": "no-cache", "X-Accel-Buffering": "no"}


def _save_report(repo_id: str, kind: str, title: str, target: str | None, result: dict) -> AnalysisReport:
    with SessionLocal() as db:
        r = AnalysisReport(repo_id=repo_id, kind=kind, title=title[:500], target=target, result=result)
        db.add(r)
        db.commit()
        db.refresh(r)
        return r


def _report_dict(r: AnalysisReport, full: bool = True) -> dict:
    d = {"id": r.id, "kind": r.kind, "title": r.title, "target": r.target, "created_at": r.created_at.isoformat()}
    if full:
        d["result"] = r.result
    return d


def _chunks_for_symbols(repo_id: str, symbol_ids: list[str], limit: int = 10) -> list[RetrievedChunk]:
    if not symbol_ids:
        return []
    with SessionLocal() as db:
        rows = db.scalars(select(CodeChunk).where(CodeChunk.repo_id == repo_id, CodeChunk.symbol_id.in_(symbol_ids))).all()
    order = {sid: i for i, sid in enumerate(symbol_ids)}
    rows = sorted(rows, key=lambda r: (order.get(r.symbol_id, 999), r.start_line))
    seen, out = set(), []
    for r in rows:
        if r.symbol_id in seen:
            continue
        seen.add(r.symbol_id)
        out.append(RetrievedChunk(id=r.id, file_path=r.file_path, start_line=r.start_line, end_line=r.end_line,
                                  language=r.language, symbol_name=r.symbol_name, symbol_type=r.symbol_type,
                                  parent_symbol=r.parent_symbol, symbol_id=r.symbol_id, content=r.content,
                                  graph_reason="analysis evidence"))
        if len(out) >= limit:
            break
    return out


def _result_from(question: str, chunks: list[RetrievedChunk], facts: list[dict], intent: str) -> RetrievalResult:
    return RetrievalResult(question=question, mode="analysis", strategy=Strategy(intent=intent, **PLANS.get(intent, PLANS["general"])),
                           chunks=chunks, graph_facts=facts, seeds=[], timings_ms={}, warnings=[], candidate_counts={})


# ------------------------------------------------------------------ impact

class ImpactRequest(BaseModel):
    node_id: str
    max_depth: int = Field(4, ge=1, le=8)


@router.post("/impact-analysis")
async def impact(req: ImpactRequest, repo: Repository = Depends(get_ready_repo)):
    result = await run_in_threadpool(analyze_impact, repo.id, req.node_id, req.max_depth)
    r = _save_report(repo.id, "impact", f"Impact of {result['target']['qualified_name']}", req.node_id, result)
    return {"report_id": r.id, **result}


# ------------------------------------------------------------------ execution flow

class EntryRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=500)


class FlowRequest(BaseModel):
    entry_id: str | None = None
    query: str | None = Field(default=None, max_length=500)
    max_depth: int = Field(6, ge=1, le=10)


@router.post("/execution-flow/entry-points")
def entry_points(req: EntryRequest, repo: Repository = Depends(get_ready_repo)):
    return {"items": find_entry_points(repo.id, req.query)}


@router.post("/execution-flow")
async def execution_flow(req: FlowRequest, repo: Repository = Depends(get_ready_repo)):
    entry = req.entry_id
    alternatives = []
    if not entry:
        if not req.query:
            raise AppError("Provide entry_id or query")
        cands = find_entry_points(repo.id, req.query)
        if not cands:
            raise NotFound("No matching entry point. Try an endpoint route or a function name.")
        entry, alternatives = cands[0]["id"], cands[1:6]
    result = await run_in_threadpool(trace_flow, repo.id, entry, req.max_depth)
    result["alternatives"] = alternatives
    r = _save_report(repo.id, "flow", f"Flow from {result['entry']['qualified_name']}", entry, result)
    return {"report_id": r.id, **result}


# ------------------------------------------------------------------ bug investigation

class BugRequest(BaseModel):
    description: str = Field("", max_length=8000)
    stack_trace: str = Field("", max_length=50000)
    file: str | None = Field(default=None, max_length=1000)
    line: int | None = Field(default=None, ge=1)


@router.post("/bug-investigation")
async def bug_investigation(req: BugRequest, repo: Repository = Depends(get_ready_repo)):
    if not (req.description.strip() or req.stack_trace.strip() or req.file):
        raise AppError("Describe the problem, paste a stack trace or point to a file/line")
    parsed = bug_mod.parse_stack_trace(req.stack_trace)
    frames = parsed["frames"]
    if req.file:
        frames = [{"language": "manual", "path": req.file, "line": req.line or 1, "function": None, "pos": -1}] + frames
    mapped = await run_in_threadpool(bug_mod.map_frames, repo.id, frames)
    neighbourhood = await run_in_threadpool(bug_mod.investigation_context, repo.id, mapped)
    query = " ".join(filter(None, [req.description, *(f"{e['type']}: {e['message']}" for e in parsed["errors"])]))[:1500] or "error"
    retriever = HybridRetriever(repo)
    retrieval = await run_in_threadpool(retriever.retrieve, query, top_k=8)
    result = {
        "query": query, "frames": mapped, "errors": parsed["errors"],
        "in_repo_frames": sum(1 for f in mapped if f["in_repo"]),
        "related": neighbourhood["related"], "tests": neighbourhood["tests"],
        "retrieval": {"chunks": [c.as_dict() for c in retrieval.chunks], "strategy": retrieval.strategy.as_dict(),
                      "graph_facts": retrieval.graph_facts, "warnings": retrieval.warnings},
        "input": req.model_dump(),
    }
    title = (parsed["errors"][-1]["type"] + ": " + parsed["errors"][-1]["message"]) if parsed["errors"] else (req.description or req.file or "Investigation")
    r = _save_report(repo.id, "bug", title[:200], req.file, result)
    return {"report_id": r.id, **result}


# ------------------------------------------------------------------ LLM narrative for reports (SSE)

class ExplainRequest(BaseModel):
    provider: str | None = None
    model: str | None = None


def _impact_context(repo: Repository, res: dict) -> tuple[str, list[RetrievedChunk], list[dict], str]:
    t = res["target"]
    ids = [t["id"]] + [d["id"] for d in res["direct_dependents"][:6]] + [a["id"] for a in res["affected_apis"][:2]]
    chunks = _chunks_for_symbols(repo.id, ids, limit=9)
    facts = []
    for d in res["direct_dependents"][:20]:
        facts.append({"source": d["qualified_name"], "source_kind": d["kind"], "source_id": d["id"], "type": d["via"],
                      "target": t["qualified_name"], "target_kind": t["kind"], "target_id": t["id"],
                      "file_path": d["file_path"], "line": d.get("line"), "resolution": "heuristic" if d["certainty"] == "inferred" else "exact"})
    summary = json.dumps({"risk": res["risk"], "affected_files": res["affected_files"][:30],
                          "affected_apis": [a["name"] for a in res["affected_apis"][:10]],
                          "related_tests": [t["name"] for t in res["related_tests"][:10]],
                          "indirect_dependents": [d["qualified_name"] for d in res["indirect_dependents"][:25]]}, indent=1)
    instr = ("Write a change-impact summary for modifying the target symbol. Sections: **Summary**, **What depends on it**, "
             "**Risk assessment** (explain the risk level using the signals), **Suggested tests**. Describe POTENTIAL impact only; "
             "never claim something will definitely break.")
    return f"What is the potential impact of changing {t['qualified_name']}?", chunks, facts, instr + "\n\nSTRUCTURED REPORT:\n" + summary


def _flow_context(repo: Repository, res: dict) -> tuple[str, list[RetrievedChunk], list[dict], str]:
    ids = [s["node"]["id"] for s in res["steps"] if not s["revisit"]][:12]
    chunks = _chunks_for_symbols(repo.id, ids, limit=12)
    facts = []
    by_id = {s["node"]["id"]: s["node"] for s in res["steps"]}
    for e in res["graph"]["edges"][:30]:
        a, b = by_id.get(e["source"]), by_id.get(e["target"])
        if a and b:
            facts.append({"source": a["qualified_name"], "source_kind": a["kind"], "source_id": a["id"], "type": e["type"],
                          "target": b["qualified_name"], "target_kind": b["kind"], "target_id": b["id"],
                          "file_path": a.get("file_path"), "line": e.get("line"), "resolution": e.get("resolution")})
    outline = "\n".join(f"{'  ' * s['depth']}{s['order']}. {s['node']['kind']} {s['node']['qualified_name']} [{s['certainty']}]" for s in res["steps"][:60])
    instr = ("Explain this execution flow step by step as a numbered list. For each step say what happens and cite it. "
             "Mark steps that rely on 'uncertain' links as Inferred. Mention database reads/writes and external calls when shown.")
    return f"Trace the execution flow starting at {res['entry']['qualified_name']}", chunks, facts, instr + "\n\nTRACED STEPS:\n" + outline


def _bug_context(repo: Repository, res: dict) -> tuple[str, list[RetrievedChunk], list[dict], str]:
    ids = [f["symbol"]["id"] for f in res["frames"] if f.get("symbol")] + [r["id"] for r in res["related"][:6]]
    chunks = _chunks_for_symbols(repo.id, ids, limit=8)
    have = {c.id for c in chunks}
    for c in res["retrieval"]["chunks"]:
        if c["id"] not in have and len(chunks) < 12:
            chunks.append(RetrievedChunk(**{k: c[k] for k in RetrievedChunk.__dataclass_fields__ if k in c}))
    inp = res["input"]
    frames = "\n".join(f"- {f['path']}:{f['line']} {f.get('function') or ''} → {'in repo: ' + f['repo_path'] if f['in_repo'] else 'outside repository'}"
                       + (f" (symbol {f['symbol']['qualified_name']})" if f.get("symbol") else "") for f in res["frames"][:20])
    instr = ("Investigate this problem. Sections: **Most likely root causes** (ranked, each with evidence citations), "
             "**How the failing code is reached**, **Suggested fixes** (describe changes; do not claim to have applied them), "
             "**What to check next**. Label uncertain conclusions as Inferred or Speculative.")
    problem = f"PROBLEM DESCRIPTION:\n{inp.get('description') or '(none)'}\n\nSTACK TRACE:\n{(inp.get('stack_trace') or '(none)')[:4000]}\n\nMAPPED FRAMES:\n{frames or '(none)'}"
    return "Investigate the reported bug", chunks, res["retrieval"]["graph_facts"][:25], instr + "\n\n" + problem


@router.post("/reports/{report_id}/explain")
async def explain_report(report_id: str, req: ExplainRequest | None = None, repo: Repository = Depends(get_ready_repo)):
    with SessionLocal() as db:
        report = db.get(AnalysisReport, report_id)
        if report is None or report.repo_id != repo.id:
            raise NotFound("Report not found")
        kind, res = report.kind, report.result
    builders = {"impact": _impact_context, "flow": _flow_context, "bug": _bug_context}
    if kind not in builders:
        raise AppError(f"Reports of kind '{kind}' have no narrative")
    llm = get_llm("analysis", provider=req.provider if req else None, model=req.model if req else None)
    question, chunks, facts, instructions = builders[kind](repo, res)
    ctx = assemble(repo.name, question, _result_from(question, chunks, facts, kind if kind != "bug" else "bug"),
                   char_budget=40000 if llm.name in CLOUD_PROVIDERS else 15000, extra_instructions=instructions)

    def on_done(answer, citations, validation):
        with SessionLocal() as db:
            r = db.get(AnalysisReport, report_id)
            r.result = {**r.result, "narrative": {"text": answer, "citations": citations, "validation": validation,
                                                  "provider": llm.name, "model": llm.model}}
            db.commit()
        return {"report_id": report_id}

    return StreamingResponse(stream_grounded(llm, repo.id, ctx, on_done=on_done), media_type="text/event-stream", headers=SSE_HEADERS)


@router.get("/reports")
def list_reports(kind: str | None = None, repo: Repository = Depends(get_ready_repo), db: Session = Depends(get_db),
                 limit: int = Query(50, le=200)):
    stmt = select(AnalysisReport).where(AnalysisReport.repo_id == repo.id)
    if kind:
        stmt = stmt.where(AnalysisReport.kind == kind)
    rows = db.scalars(stmt.order_by(AnalysisReport.created_at.desc()).limit(limit)).all()
    return {"items": [_report_dict(r, full=False) for r in rows]}


@router.get("/reports/{report_id}")
def get_report(report_id: str, repo: Repository = Depends(get_ready_repo), db: Session = Depends(get_db)):
    r = db.get(AnalysisReport, report_id)
    if r is None or r.repo_id != repo.id:
        raise NotFound("Report not found")
    return _report_dict(r)


@router.delete("/reports/{report_id}", status_code=204)
def delete_report(report_id: str, repo: Repository = Depends(get_ready_repo), db: Session = Depends(get_db)):
    r = db.get(AnalysisReport, report_id)
    if r is None or r.repo_id != repo.id:
        raise NotFound("Report not found")
    db.delete(r)
    db.commit()


# ------------------------------------------------------------------ documentation

def _docs_report(db: Session, repo_id: str) -> AnalysisReport | None:
    return db.scalars(select(AnalysisReport).where(AnalysisReport.repo_id == repo_id, AnalysisReport.kind == "docs")
                      .order_by(AnalysisReport.created_at.desc())).first()


@router.get("/documentation")
async def documentation(repo: Repository = Depends(get_ready_repo), db: Session = Depends(get_db)):
    doc = await run_in_threadpool(generate_reference_docs, repo.id)
    rep = _docs_report(db, repo.id)
    narratives = (rep.result or {}).get("narratives", {}) if rep else {}
    return {**doc, "narratives": narratives, "narrative_sections": list(NARRATIVE_PROMPTS)}


class NarrativeRequest(BaseModel):
    section: Literal["overview", "architecture", "modules", "api", "database", "setup", "flows"]
    provider: str | None = None
    model: str | None = None


@router.post("/documentation/narrative")
async def documentation_narrative(req: NarrativeRequest, repo: Repository = Depends(get_ready_repo)):
    llm = get_llm("analysis", provider=req.provider, model=req.model)
    prompt = NARRATIVE_PROMPTS[req.section]
    queries = {"overview": "project overview main entry points README", "architecture": "architecture modules dependencies layers",
               "modules": "main modules services classes", "api": "API endpoints routes handlers",
               "database": "database models tables queries", "setup": "setup install configuration README package requirements",
               "flows": "what happens when a request is handled authentication login flow"}
    retriever = HybridRetriever(repo)
    result = await run_in_threadpool(retriever.retrieve, queries[req.section], top_k=12)
    reference = await run_in_threadpool(generate_reference_docs, repo.id)
    extra = "REFERENCE FACTS (deterministic, from the index):\n" + reference["sections"].get(req.section if req.section in reference["sections"] else "overview", "")[:6000]
    ctx = assemble(repo.name, prompt, result, char_budget=40000 if llm.name in CLOUD_PROVIDERS else 14000,
                   extra_context=extra,
                   extra_instructions="Write documentation in Markdown with a level-2 heading. Only document what the sources show; cite with [S#]/[F#].")

    def on_done(answer, citations, validation):
        with SessionLocal() as db:
            rep = _docs_report(db, repo.id)
            if rep is None:
                rep = AnalysisReport(repo_id=repo.id, kind="docs", title="Documentation narratives", result={"narratives": {}})
                db.add(rep)
                db.flush()
            narratives = dict((rep.result or {}).get("narratives", {}))
            narratives[req.section] = answer
            cites = dict((rep.result or {}).get("citations", {}))
            cites[req.section] = citations
            rep.result = {"narratives": narratives, "citations": cites}
            db.commit()
        return {"section": req.section}

    return StreamingResponse(stream_grounded(llm, repo.id, ctx, on_done=on_done, max_tokens=1800),
                             media_type="text/event-stream", headers=SSE_HEADERS)


@router.get("/documentation/export", response_class=PlainTextResponse)
async def export_documentation(repo: Repository = Depends(get_ready_repo), db: Session = Depends(get_db)):
    doc = await run_in_threadpool(generate_reference_docs, repo.id)
    rep = _docs_report(db, repo.id)
    md = to_markdown(doc, (rep.result or {}).get("narratives", {}) if rep else {})
    filename = f"{repo.name.replace('/', '_').replace(' ', '_')}_documentation.md"
    return PlainTextResponse(md, media_type="text/markdown", headers={"Content-Disposition": f'attachment; filename="{filename}"'})


@router.get("/architecture-health")
async def arch_health(repo: Repository = Depends(get_ready_repo)):
    return await run_in_threadpool(architecture_health, get_graph_store().nx_graph(repo.id))


# ------------------------------------------------------------------ evaluation lab

class QuestionCreate(BaseModel):
    question: str = Field(..., min_length=3, max_length=2000)
    expected_files: list[str] = Field(default_factory=list, max_length=50)
    expected_symbols: list[str] = Field(default_factory=list, max_length=50)
    reference_answer: str | None = Field(default=None, max_length=8000)


class EvalRunRequest(BaseModel):
    question_ids: list[str] | None = None
    modes: list[Literal["vector", "keyword", "graph", "hybrid"]] = Field(default_factory=lambda: ["vector", "keyword", "graph", "hybrid"])
    k: int = Field(5, ge=1, le=20)
    with_answers: bool = False
    provider: str | None = None


@router.get("/eval/questions")
def eval_questions(repo: Repository = Depends(get_ready_repo), db: Session = Depends(get_db)):
    rows = db.scalars(select(EvalQuestion).where((EvalQuestion.repo_id == repo.id) | (EvalQuestion.repo_id.is_(None)))).all()
    return {"items": [{"id": q.id, "question": q.question, "dataset": q.dataset, "builtin": q.builtin,
                       "expected_files": q.expected_files, "expected_symbols": q.expected_symbols,
                       "reference_answer": q.reference_answer} for q in rows],
            "datasets": [{"name": k, "description": v.get("description")} for k, v in builtin_datasets().items()]}


@router.post("/eval/questions", status_code=201)
def add_eval_question(req: QuestionCreate, repo: Repository = Depends(get_ready_repo), db: Session = Depends(get_db)):
    q = EvalQuestion(repo_id=repo.id, dataset="custom", question=req.question, expected_files=req.expected_files,
                     expected_symbols=req.expected_symbols, reference_answer=req.reference_answer, builtin=False)
    db.add(q)
    db.commit()
    return {"id": q.id}


@router.delete("/eval/questions/{qid}", status_code=204)
def delete_eval_question(qid: str, repo: Repository = Depends(get_ready_repo), db: Session = Depends(get_db)):
    q = db.get(EvalQuestion, qid)
    if q is None or q.repo_id != repo.id:
        raise NotFound("Question not found (built-in questions cannot be deleted)")
    db.delete(q)
    db.commit()


@router.post("/eval/run")
async def eval_run(req: EvalRunRequest, repo: Repository = Depends(get_ready_repo)):
    result = await run_evaluation(repo.id, req.question_ids, list(req.modes), req.k, req.with_answers, req.provider)
    with SessionLocal() as db:
        run = EvalRun(repo_id=repo.id, config=req.model_dump(), results=result["results"],
                      summary={"summary": result["summary"], "k": result["k"], "llm": result["llm"],
                               "llm_error": result["llm_error"], "question_count": result["question_count"]})
        db.add(run)
        db.commit()
        return {"run_id": run.id, **result}


@router.get("/eval/runs")
def eval_runs(repo: Repository = Depends(get_ready_repo), db: Session = Depends(get_db)):
    rows = db.scalars(select(EvalRun).where(EvalRun.repo_id == repo.id).order_by(EvalRun.created_at.desc()).limit(30)).all()
    return {"items": [{"id": r.id, "created_at": r.created_at.isoformat(), "config": r.config, "summary": r.summary} for r in rows]}


@router.get("/eval/runs/{run_id}")
def eval_run_detail(run_id: str, repo: Repository = Depends(get_ready_repo), db: Session = Depends(get_db)):
    r = db.get(EvalRun, run_id)
    if r is None or r.repo_id != repo.id:
        raise NotFound("Run not found")
    return {"id": r.id, "created_at": r.created_at.isoformat(), "config": r.config, "summary": r.summary, "results": r.results}


@router.get("/eval/graph-metrics")
async def eval_graph_metrics(dataset: str = "demo_shop", repo: Repository = Depends(get_ready_repo)):
    return await run_in_threadpool(graph_metrics, repo.id, dataset)
