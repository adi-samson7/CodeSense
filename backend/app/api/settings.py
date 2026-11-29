from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any, Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core import app_settings
from app.core.app_settings import CLOUD_PROVIDERS, PROVIDERS, ai_settings_public, get_section, put_section, update_ai_settings
from app.core.config import get_settings
from app.core.errors import AppError
from app.database.session import get_db
from app.graph.store import get_graph_store
from app.llm.providers import build_provider
from app.models.entities import (
    AnalysisReport, ChatMessage, ChatSession, CodeChunk, CodeSymbol, IndexedFile, IndexingJob, Repository,
)
from app.retrieval import embeddings, vector_store

router = APIRouter(prefix="/api", tags=["settings"])


class ProviderPatch(BaseModel):
    model: str | None = Field(default=None, max_length=200)
    base_url: str | None = Field(default=None, max_length=500)
    api_key: str | None = Field(default=None, max_length=500)  # "" clears; omitted keeps
    num_ctx: int | None = Field(default=None, ge=512, le=262144)


class ModelSettingsPatch(BaseModel):
    active_provider: Literal["ollama", "gemini", "openai", "anthropic"] | None = None
    analysis_provider: Literal["ollama", "gemini", "openai", "anthropic"] | None | Literal[""] = None
    temperature: float | None = Field(default=None, ge=0, le=2)
    max_output_tokens: int | None = Field(default=None, ge=64, le=32000)
    providers: dict[str, ProviderPatch] | None = None
    cloud_consent: dict[str, bool] | None = None
    embedding_model: str | None = Field(default=None, max_length=300)
    reranker_model: str | None = Field(default=None, max_length=300)
    reranker_enabled: bool | None = None


def _models_payload() -> dict[str, Any]:
    m = get_section("models")
    return {"ai": ai_settings_public(), "models": m,
            "embedding_loaded": embeddings.is_loaded(m["embedding_model"]),
            "reranker_loaded": embeddings.is_loaded(m["reranker_model"], "rerank")}


@router.get("/settings/models")
def get_models():
    return _models_payload()


@router.put("/settings/models")
def put_models(req: ModelSettingsPatch):
    patch = req.model_dump(exclude_unset=True)
    models_patch = {k: patch.pop(k) for k in ("embedding_model", "reranker_model", "reranker_enabled") if k in patch}
    if "providers" in patch:
        patch["providers"] = {k: {kk: vv for kk, vv in v.items() if vv is not None or kk == "api_key"}
                              for k, v in (patch["providers"] or {}).items() if k in PROVIDERS}
        for v in patch["providers"].values():
            if "api_key" in v and v["api_key"] is None:
                v.pop("api_key")
    if patch.get("analysis_provider") == "":
        patch["analysis_provider"] = None
    target = patch.get("active_provider")
    if target in CLOUD_PROVIDERS:
        consent = (patch.get("cloud_consent") or {}).get(target, get_section("ai")["cloud_consent"].get(target))
        if not consent:
            raise AppError(f"Confirm that code context may be sent to {target} before making it the active provider", status_code=400)
    update_ai_settings(patch)
    if models_patch:
        put_section("models", models_patch)
    return _models_payload()


class ProviderTest(BaseModel):
    model: str | None = None
    base_url: str | None = None
    api_key: str | None = None


@router.post("/settings/providers/{name}/test")
async def test_provider(name: str, req: ProviderTest | None = None):
    """Check connectivity and list models. An unsaved key can be tested; nothing is persisted.
    Only a models-list call is made (no code is sent)."""
    if name not in PROVIDERS:
        raise AppError("Unknown provider", status_code=404)
    overrides = req.model_dump(exclude_none=True) if req else {}
    try:
        provider = build_provider(name, overrides, require_consent=False)
        info = await provider.health()
        return {"ok": True, "provider": name, **info}
    except AppError as exc:
        return {"ok": False, "provider": name, "error": exc.message}
    except Exception as exc:
        return {"ok": False, "provider": name, "error": f"{type(exc).__name__}: {exc}"}


@router.get("/settings/providers/{name}/models")
async def provider_models(name: str):
    """Live model list for a provider using its SAVED key (fetched from the provider, nothing hard-coded).
    Only a models-list call is made, so no code context leaves the machine and consent is not required."""
    if name not in PROVIDERS:
        raise AppError("Unknown provider", status_code=404)
    try:
        provider = build_provider(name, {}, require_consent=False)
        models = await provider.list_models()
        return {"ok": True, "provider": name, "models": models, "current": provider.model}
    except AppError as exc:
        return {"ok": False, "provider": name, "models": [], "error": exc.message}
    except Exception as exc:
        return {"ok": False, "provider": name, "models": [], "error": f"{type(exc).__name__}: {exc}"}


@router.get("/settings/ollama")
async def ollama_status():
    try:
        p = build_provider("ollama")
        return {"ok": True, **(await p.health())}
    except AppError as exc:
        return {"ok": False, "error": exc.message}


@router.get("/settings/indexing")
def get_indexing():
    return get_section("indexing")


class IndexingPatch(BaseModel):
    max_file_size_kb: int | None = Field(default=None, ge=8, le=10240)
    chunk_max_lines: int | None = Field(default=None, ge=20, le=600)
    embedding_batch_size: int | None = Field(default=None, ge=1, le=512)
    respect_gitignore: bool | None = None
    global_excludes: list[str] | None = Field(default=None, max_length=500)


@router.put("/settings/indexing")
def put_indexing(req: IndexingPatch):
    return put_section("indexing", req.model_dump(exclude_none=True))


class RetrievalPatch(BaseModel):
    top_k: int | None = Field(default=None, ge=1, le=30)
    candidates: int | None = Field(default=None, ge=5, le=200)
    graph_hops: int | None = Field(default=None, ge=1, le=4)
    rrf_k: int | None = Field(default=None, ge=1, le=500)


@router.get("/settings/retrieval")
def get_retrieval():
    return get_section("retrieval")


@router.put("/settings/retrieval")
def put_retrieval(req: RetrievalPatch):
    return put_section("retrieval", req.model_dump(exclude_none=True))


def _dir_size(p: Path) -> int:
    total = 0
    if not p.exists():
        return 0
    for f in p.rglob("*"):
        try:
            if f.is_file():
                total += f.stat().st_size
        except OSError:
            pass
    return total


@router.get("/settings/storage")
def storage(db: Session = Depends(get_db)):
    s = get_settings()
    return {
        "data_dir": str(s.data_dir),
        "sizes": {"repositories": _dir_size(s.repositories_dir), "embeddings": _dir_size(s.embeddings_dir),
                  "application": _dir_size(s.application_dir)},
        "counts": {
            "repositories": db.scalar(select(func.count()).select_from(Repository)),
            "files": db.scalar(select(func.count()).select_from(IndexedFile)),
            "symbols": db.scalar(select(func.count()).select_from(CodeSymbol)),
            "chunks": db.scalar(select(func.count()).select_from(CodeChunk)),
            "chat_messages": db.scalar(select(func.count()).select_from(ChatMessage)),
            "reports": db.scalar(select(func.count()).select_from(AnalysisReport)),
        },
        "graph_backend": get_graph_store().backend,
        "vector_mode": "server" if s.qdrant_url else "embedded",
        "database_url": s.resolved_database_url.split("///")[0] + "///…" if s.resolved_database_url.startswith("sqlite") else "configured",
    }


@router.post("/settings/storage/prune")
def prune(db: Session = Depends(get_db)):
    """Remove orphaned managed clones and vector collections that belong to no repository."""
    s = get_settings()
    ids = set(db.scalars(select(Repository.id)))
    removed_dirs = []
    if s.repositories_dir.exists():
        for child in s.repositories_dir.iterdir():
            if child.is_dir() and child.name not in ids:
                shutil.rmtree(child, ignore_errors=True)
                removed_dirs.append(child.name)
    removed_cols = []
    try:
        client = vector_store.get_client()
        for c in client.get_collections().collections:
            if c.name.startswith("codesense_") and c.name.removeprefix("codesense_") not in ids:
                client.delete_collection(c.name)
                removed_cols.append(c.name)
    except Exception as exc:
        return {"removed_directories": removed_dirs, "removed_collections": removed_cols, "warning": str(exc)}
    return {"removed_directories": removed_dirs, "removed_collections": removed_cols}


@router.get("/settings/general")
def get_general():
    return get_section("general")


@router.put("/settings/general")
def put_general(value: dict[str, Any]):
    allowed = {k: v for k, v in value.items() if k in {"theme"}}
    return put_section("general", allowed)


# ------------------------------------------------------------------ health & dashboard

@router.get("/health")
async def health():
    s = get_settings()
    out: dict[str, Any] = {"app": s.app_name, "status": "ok", "components": {}}
    comps = out["components"]
    try:
        from app.database.session import SessionLocal

        with SessionLocal() as db:
            db.execute(select(1))
        comps["sqlite"] = {"status": "ok"}
    except Exception as exc:
        comps["sqlite"] = {"status": "error", "error": str(exc)}
    store = get_graph_store()
    try:
        comps["graph"] = store.health()
        if s.graph_backend == "neo4j" and store.backend != "neo4j":
            comps["graph"] = {"status": "degraded", "backend": store.backend, "error": "Neo4j unreachable; using embedded store"}
    except Exception as exc:
        comps["graph"] = {"status": "error", "backend": store.backend, "error": str(exc)}
    try:
        comps["vector"] = vector_store.health()
    except Exception as exc:
        comps["vector"] = {"status": "error", "error": str(exc)}
    ai = get_section("ai")
    active = ai["active_provider"]
    try:
        p = build_provider(active, require_consent=False)
        info = await p.health()
        comps["llm"] = {"status": "ok" if info.get("model_available") is not False else "degraded",
                        "provider": active, "model": p.model,
                        "error": None if info.get("model_available") is not False else f"Model {p.model} not found"}
    except Exception as exc:
        comps["llm"] = {"status": "error", "provider": active, "error": getattr(exc, "message", str(exc))}
    m = get_section("models")
    comps["embeddings"] = {"status": "ok" if embeddings.is_loaded(m["embedding_model"]) else "idle",
                           "model": m["embedding_model"], "error": embeddings.last_error(m["embedding_model"])}
    if any(c.get("status") == "error" for c in comps.values()):
        out["status"] = "degraded"
    return out


@router.get("/dashboard")
def dashboard(db: Session = Depends(get_db)):
    repos = db.scalars(select(Repository).order_by(Repository.created_at.desc())).all()
    languages: dict[str, int] = {}
    for r in repos:
        for lang, info in (r.languages or {}).items():
            languages[lang] = languages.get(lang, 0) + (info.get("files", 0) if isinstance(info, dict) else int(info))
    sessions = db.execute(select(ChatSession, Repository.name).join(Repository, Repository.id == ChatSession.repo_id)
                          .order_by(ChatSession.updated_at.desc()).limit(8)).all()
    reports = db.execute(select(AnalysisReport, Repository.name).join(Repository, Repository.id == AnalysisReport.repo_id)
                         .order_by(AnalysisReport.created_at.desc()).limit(8)).all()
    jobs = db.execute(select(IndexingJob, Repository.name).join(Repository, Repository.id == IndexingJob.repo_id)
                      .order_by(IndexingJob.created_at.desc()).limit(10)).all()
    graph_nodes = sum(sum((r.stats or {}).get("nodes", {}).values()) for r in repos)
    graph_edges = sum(sum((r.stats or {}).get("edges", {}).values()) for r in repos)
    return {
        "totals": {
            "repositories": len(repos), "files": sum(r.file_count for r in repos),
            "functions": sum(r.function_count for r in repos), "classes": sum(r.class_count for r in repos),
            "modules": sum(r.module_count for r in repos),
            "endpoints": sum((r.stats or {}).get("endpoints", 0) for r in repos),
            "graph_nodes": graph_nodes, "graph_edges": graph_edges,
            "chunks": sum((r.stats or {}).get("chunks", 0) for r in repos),
        },
        "languages": dict(sorted(languages.items(), key=lambda x: -x[1])),
        "recent_repositories": [{"id": r.id, "name": r.name, "status": r.status, "source_type": r.source_type,
                                 "file_count": r.file_count, "languages": list((r.languages or {}).keys())[:4],
                                 "last_indexed_at": r.last_indexed_at.isoformat() if r.last_indexed_at else None} for r in repos[:6]],
        "recent_sessions": [{"id": s.id, "repo_id": s.repo_id, "repo_name": name, "title": s.title,
                             "updated_at": s.updated_at.isoformat()} for s, name in sessions],
        "recent_reports": [{"id": r.id, "repo_id": r.repo_id, "repo_name": name, "kind": r.kind, "title": r.title,
                            "created_at": r.created_at.isoformat()} for r, name in reports],
        "indexing_activity": [{"id": j.id, "repo_id": j.repo_id, "repo_name": name, "status": j.status, "phase": j.phase,
                               "progress": j.progress, "created_at": j.created_at.isoformat(),
                               "finished_at": j.finished_at.isoformat() if j.finished_at else None,
                               "changes": (j.stats or {}).get("changes")} for j, name in jobs],
    }
