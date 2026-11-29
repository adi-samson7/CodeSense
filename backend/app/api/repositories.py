from __future__ import annotations

import asyncio
import os
import shutil
import tempfile
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.api.deps import get_repo, repo_dict
from app.core.config import PROJECT_ROOT, get_settings
from app.core.errors import AppError, NotFound
from app.core.secrets import encrypt, decrypt
from app.database.session import get_db
from app.graph.analytics import compute_analytics
from app.graph.store import get_graph_store
from app.ingestion import importers
from app.ingestion.security import redact_secrets, safe_join
from app.models.entities import (
    CodeSymbol, IndexedFile, IndexingJob, Repository, RepositoryBranch,
)
from app.rag.streaming import sse
from app.retrieval import bm25, vector_store
from app.workers.indexer import get_job_manager

router = APIRouter(prefix="/api/repositories", tags=["repositories"])


class ImportRequest(BaseModel):
    source_type: Literal["local", "github"]
    path: str | None = None
    url: str | None = None
    branch: str | None = Field(default=None, max_length=200)
    token: str | None = Field(default=None, max_length=500)
    name: str | None = Field(default=None, max_length=200)
    exclude_patterns: list[str] = Field(default_factory=list, max_length=200)
    auto_index: bool = True


class BranchesRequest(BaseModel):
    url: str
    token: str | None = None


class UpdateRequest(BaseModel):
    name: str | None = Field(default=None, max_length=200)
    branch: str | None = Field(default=None, max_length=200)
    exclude_patterns: list[str] | None = None
    token: str | None = None


class IndexRequest(BaseModel):
    full: bool = False


def _job_dict(j: IndexingJob | None) -> dict | None:
    if j is None:
        return None
    return {"id": j.id, "repo_id": j.repo_id, "status": j.status, "phase": j.phase, "progress": j.progress,
            "message": j.message, "stats": j.stats or {}, "error": j.error, "attempt": j.attempt, "full": j.full,
            "created_at": j.created_at.isoformat() if j.created_at else None,
            "started_at": j.started_at.isoformat() if j.started_at else None,
            "finished_at": j.finished_at.isoformat() if j.finished_at else None}


@router.get("")
def list_repositories(db: Session = Depends(get_db)):
    repos = db.scalars(select(Repository).order_by(Repository.created_at.desc())).all()
    return {"items": [repo_dict(r) for r in repos]}


@router.post("/github/branches")
def github_branches(req: BranchesRequest):
    branches, default = importers.list_remote_branches(req.url, req.token)
    return {"branches": branches, "default": default}


def _create(db: Session, *, name: str, source_type: str, source: str, local_path: str, branch: str | None,
            token: str | None, excludes: list[str], branches: list[str] | None = None, default_branch: str | None = None) -> Repository:
    repo = Repository(name=name, source_type=source_type, source=source, local_path=local_path, branch=branch,
                      encrypted_token=encrypt(token) if token else None, exclude_patterns=excludes, status="pending")
    db.add(repo)
    db.flush()
    for b in branches or []:
        db.add(RepositoryBranch(repo_id=repo.id, name=b, is_default=b == default_branch))
    db.commit()
    db.refresh(repo)
    return repo


@router.post("/import", status_code=201)
async def import_repository(req: ImportRequest, db: Session = Depends(get_db)):
    if req.source_type == "local":
        path = importers.validate_local_folder(req.path or "")
        dup = db.scalars(select(Repository).where(Repository.local_path == str(path))).first()
        if dup:
            raise AppError(f"This folder is already imported as '{dup.name}'", status_code=409)
        repo = _create(db, name=req.name or path.name, source_type="local", source=str(path), local_path=str(path),
                       branch=None, token=None, excludes=req.exclude_patterns)
    else:
        owner, name = importers.parse_github_url(req.url or "")
        clean_url = f"https://github.com/{owner}/{name}"
        branches, default = await run_in_threadpool(importers.list_remote_branches, clean_url, req.token)
        branch = req.branch or default
        if branch and branches and branch not in branches:
            raise AppError(f"Branch '{branch}' does not exist. Available: {', '.join(branches[:20])}")
        repo = _create(db, name=req.name or f"{owner}/{name}", source_type="github", source=clean_url,
                       local_path="", branch=branch, token=req.token, excludes=req.exclude_patterns,
                       branches=branches, default_branch=default)
        dest = get_settings().repositories_dir / repo.id
        try:
            await run_in_threadpool(importers.clone_github, clean_url, dest, branch, req.token)
        except Exception:
            db.delete(repo)
            db.commit()
            raise
        repo.local_path = str(dest)
        db.commit()
    if req.auto_index:
        get_job_manager().submit(repo.id, full=True)
    db.refresh(repo)
    return repo_dict(repo)


@router.post("/import/zip", status_code=201)
async def import_zip(file: UploadFile = File(...), name: str | None = Form(None), auto_index: bool = Form(True),
                     db: Session = Depends(get_db)):
    settings = get_settings()
    limit = settings.max_zip_size_mb * 1024 * 1024
    if not (file.filename or "").lower().endswith(".zip"):
        raise AppError("Please upload a .zip archive")
    fd, tmp_name = tempfile.mkstemp(suffix=".zip")
    os.close(fd)
    tmp = Path(tmp_name)
    size = 0
    try:
        with tmp.open("wb") as out:
            while chunk := await file.read(1024 * 1024):
                size += len(chunk)
                if size > limit:
                    raise AppError(f"ZIP exceeds the {settings.max_zip_size_mb} MB limit", status_code=413)
                out.write(chunk)
        repo = _create(db, name=name or Path(file.filename or "upload").stem, source_type="zip",
                       source=file.filename or "upload.zip", local_path="", branch=None, token=None, excludes=[])
        dest = settings.repositories_dir / repo.id
        try:
            root = await run_in_threadpool(importers.extract_zip_safely, tmp, dest)
        except Exception:
            importers.remove_tree(dest)
            db.delete(repo)
            db.commit()
            raise
        repo.local_path = str(root)
        db.commit()
    finally:
        tmp.unlink(missing_ok=True)
    if auto_index:
        get_job_manager().submit(repo.id, full=True)
    db.refresh(repo)
    return repo_dict(repo)


@router.post("/import/sample", status_code=201)
def import_sample(db: Session = Depends(get_db)):
    """Import the bundled demo repository (used by the evaluation lab)."""
    path = (PROJECT_ROOT / "samples" / "demo_shop").resolve()
    if not path.is_dir():
        raise NotFound("Sample repository is missing")
    dup = db.scalars(select(Repository).where(Repository.local_path == str(path))).first()
    if dup:
        return repo_dict(dup)
    repo = _create(db, name="demo_shop (sample)", source_type="local", source=str(path), local_path=str(path),
                   branch=None, token=None, excludes=[])
    get_job_manager().submit(repo.id, full=True)
    return repo_dict(repo)


@router.get("/{repo_id}")
def get_repository(repo: Repository = Depends(get_repo)):
    return repo_dict(repo)


@router.patch("/{repo_id}")
async def update_repository(req: UpdateRequest, repo: Repository = Depends(get_repo), db: Session = Depends(get_db)):
    reindex_full = False
    if req.name:
        repo.name = req.name
    if req.exclude_patterns is not None:
        repo.exclude_patterns = req.exclude_patterns
    if req.token is not None:
        repo.encrypted_token = encrypt(req.token) if req.token else None
    if req.branch and req.branch != repo.branch:
        if repo.source_type != "github":
            raise AppError("Branches can only be changed for GitHub repositories")
        token = decrypt(repo.encrypted_token) if repo.encrypted_token else None
        await run_in_threadpool(importers.clone_github, repo.source, Path(repo.local_path), req.branch, token)
        repo.branch = req.branch
        reindex_full = True
    db.commit()
    if reindex_full:
        get_job_manager().submit(repo.id, full=True)
    db.refresh(repo)
    return repo_dict(repo)


@router.delete("/{repo_id}", status_code=204)
def delete_repository(repo: Repository = Depends(get_repo), db: Session = Depends(get_db)):
    if get_job_manager().is_active(repo.id):
        raise AppError("Cancel the running indexing job before removing this repository", status_code=409)
    repo_id, source_type, local_path = repo.id, repo.source_type, repo.local_path
    get_graph_store().delete_repo(repo_id)
    try:
        vector_store.delete_collection(repo_id)
    except Exception:
        pass
    bm25.invalidate(repo_id)
    db.delete(repo)
    db.commit()
    if source_type in {"zip", "github"}:
        managed = (get_settings().repositories_dir / repo_id).resolve()
        if managed.exists() and get_settings().repositories_dir.resolve() in managed.parents:
            importers.remove_tree(managed)
    return None


# ------------------------------------------------------------------ indexing

@router.post("/{repo_id}/index", status_code=202)
def start_index(req: IndexRequest | None = None, repo: Repository = Depends(get_repo)):
    job = get_job_manager().submit(repo.id, full=bool(req and req.full))
    return _job_dict(job)


@router.get("/{repo_id}/index/status")
def index_status(repo: Repository = Depends(get_repo), db: Session = Depends(get_db)):
    job = db.scalars(select(IndexingJob).where(IndexingJob.repo_id == repo.id).order_by(IndexingJob.created_at.desc())).first()
    return {"repository_status": repo.status, "job": _job_dict(job)}


@router.get("/{repo_id}/index/jobs")
def index_jobs(repo: Repository = Depends(get_repo), db: Session = Depends(get_db), limit: int = Query(20, le=100)):
    jobs = db.scalars(select(IndexingJob).where(IndexingJob.repo_id == repo.id).order_by(IndexingJob.created_at.desc()).limit(limit)).all()
    return {"items": [_job_dict(j) for j in jobs]}


@router.post("/{repo_id}/index/{job_id}/cancel")
def cancel_index(job_id: str, repo: Repository = Depends(get_repo)):
    ok = get_job_manager().cancel(job_id)
    if not ok:
        raise AppError("Job is not running", status_code=409)
    return {"cancelling": True}


@router.post("/{repo_id}/index/retry", status_code=202)
def retry_index(repo: Repository = Depends(get_repo), db: Session = Depends(get_db)):
    last = db.scalars(select(IndexingJob).where(IndexingJob.repo_id == repo.id).order_by(IndexingJob.created_at.desc())).first()
    job = get_job_manager().submit(repo.id, full=bool(last.full) if last else True, attempt=(last.attempt + 1) if last else 1)
    return _job_dict(job)


@router.get("/{repo_id}/index/stream")
async def index_stream(repo_id: str):
    """SSE stream of the latest job's progress until it finishes."""
    from app.database.session import SessionLocal

    async def gen():
        last = None
        idle = 0
        while True:
            with SessionLocal() as db:
                job = db.scalars(select(IndexingJob).where(IndexingJob.repo_id == repo_id).order_by(IndexingJob.created_at.desc())).first()
                data = _job_dict(job)
            if data != last:
                yield sse("progress", data)
                last = data
                idle = 0
            else:
                idle += 1
                if idle % 30 == 0:
                    yield ": keep-alive\n\n"
            if data is None or data["status"] not in {"queued", "running"}:
                yield sse("end", data)
                return
            await asyncio.sleep(0.5)

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})


# ------------------------------------------------------------------ files & symbols

@router.get("/{repo_id}/files")
def list_files(repo: Repository = Depends(get_repo), db: Session = Depends(get_db)):
    rows = db.execute(select(IndexedFile.path, IndexedFile.language, IndexedFile.line_count, IndexedFile.size,
                             IndexedFile.status, IndexedFile.error).where(IndexedFile.repo_id == repo.id)
                      .order_by(IndexedFile.path)).all()
    counts = dict(db.execute(select(CodeSymbol.file_path, func.count()).where(CodeSymbol.repo_id == repo.id)
                             .group_by(CodeSymbol.file_path)).all())
    return {"items": [{"path": r.path, "language": r.language, "lines": r.line_count, "size": r.size,
                       "status": r.status, "error": r.error, "symbols": counts.get(r.path, 0)} for r in rows]}


@router.get("/{repo_id}/files/content")
def file_content(path: str, repo: Repository = Depends(get_repo), db: Session = Depends(get_db)):
    row = db.scalars(select(IndexedFile).where(IndexedFile.repo_id == repo.id, IndexedFile.path == path)).first()
    if row is None:
        raise NotFound("File is not part of the index (excluded, secret or unsupported)")
    try:
        full = safe_join(Path(repo.local_path), path)
    except ValueError as exc:
        raise AppError(str(exc), status_code=400)
    if not full.is_file():
        raise NotFound("File no longer exists on disk; re-index the repository")
    text = full.read_text(encoding="utf-8", errors="replace")
    redacted, n = redact_secrets(text)
    symbols = db.scalars(select(CodeSymbol).where(CodeSymbol.repo_id == repo.id, CodeSymbol.file_path == path)
                         .order_by(CodeSymbol.start_line)).all()
    return {"path": path, "language": row.language, "content": redacted, "redactions": n, "lines": row.line_count,
            "stale": row.sha256 != _sha(full), "parse_errors": row.error,
            "symbols": [{"id": s.id, "name": s.name, "qualified_name": s.qualified_name, "kind": s.kind,
                         "start_line": s.start_line, "end_line": s.end_line, "signature": s.signature} for s in symbols]}


def _sha(p: Path) -> str:
    from app.ingestion.scanner import hash_file

    return hash_file(p)


@router.get("/{repo_id}/symbols")
def list_symbols(repo: Repository = Depends(get_repo), db: Session = Depends(get_db), q: str | None = None,
                 kind: list[str] | None = Query(None), file: str | None = None,
                 page: int = Query(1, ge=1), page_size: int = Query(50, ge=1, le=500)):
    stmt = select(CodeSymbol).where(CodeSymbol.repo_id == repo.id)
    if q:
        like = f"%{q}%"
        stmt = stmt.where(or_(CodeSymbol.name.ilike(like), CodeSymbol.qualified_name.ilike(like)))
    if kind:
        stmt = stmt.where(CodeSymbol.kind.in_(kind))
    if file:
        stmt = stmt.where(CodeSymbol.file_path == file)
    total = db.scalar(select(func.count()).select_from(stmt.subquery()))
    rows = db.scalars(stmt.order_by(func.length(CodeSymbol.name), CodeSymbol.name).offset((page - 1) * page_size).limit(page_size)).all()
    return {"total": total, "page": page, "page_size": page_size,
            "items": [{"id": s.id, "name": s.name, "qualified_name": s.qualified_name, "kind": s.kind,
                       "file_path": s.file_path, "start_line": s.start_line, "end_line": s.end_line,
                       "signature": s.signature, "docstring": s.docstring, "language": s.language} for s in rows]}


@router.get("/{repo_id}/overview")
def overview(repo: Repository = Depends(get_repo), db: Session = Depends(get_db)):
    g = get_graph_store().nx_graph(repo.id)
    analytics = compute_analytics(g, top=8) if g.number_of_nodes() else None
    dirs: dict[str, dict] = {}
    per_dir: dict[str, int] = {}
    for path, lines, lang in db.execute(select(IndexedFile.path, IndexedFile.line_count, IndexedFile.language)
                                        .where(IndexedFile.repo_id == repo.id)):
        top = path.split("/")[0] if "/" in path else "."
        d = dirs.setdefault(top, {"name": top, "files": 0, "lines": 0})
        d["files"] += 1
        d["lines"] += lines
        parent = path.rsplit("/", 1)[0] if "/" in path else ""
        per_dir[parent] = per_dir.get(parent, 0) + 1
    modules = [{"id": n, "name": d["name"], "path": (d.get("props") or {}).get("path"),
                "files": per_dir.get((d.get("props") or {}).get("path") or "", 0), "dependents": sum(1 for _, _, e in g.in_edges(n, data=True) if e["type"] == "DEPENDS_ON"),
                "dependencies": sum(1 for _, _, e in g.out_edges(n, data=True) if e["type"] == "DEPENDS_ON")}
               for n, d in g.nodes(data=True) if d["kind"] == "Module"]
    modules.sort(key=lambda m: -(m["dependents"] + m["dependencies"]))
    module_edges = [{"source": u, "target": v, "weight": (d.get("props") or {}).get("weight", 1)}
                    for u, v, d in g.edges(data=True) if d["type"] == "DEPENDS_ON"]
    last_job = db.scalars(select(IndexingJob).where(IndexingJob.repo_id == repo.id, IndexingJob.status.like("completed%"))
                          .order_by(IndexingJob.created_at.desc())).first()
    return {"repository": repo_dict(repo), "top_level": sorted(dirs.values(), key=lambda d: -d["lines"]),
            "modules": modules[:40], "module_edges": module_edges[:300], "analytics": analytics,
            "recent_changes": (last_job.stats or {}).get("changes") if last_job else None,
            "last_job": _job_dict(last_job)}


# ------------------------------------------------------------------ server folder browser (for local import)

fs_router = APIRouter(prefix="/api/fs", tags=["filesystem"])


@fs_router.get("/browse")
def browse(path: str | None = None):
    """List sub-directories (names only) so the user can pick a local folder to import.

    Browsers cannot grant arbitrary filesystem access, so local import uses a server-side path.
    Restricted to CODESENSE_ALLOWED_LOCAL_ROOTS when configured."""
    settings = get_settings()
    roots = [Path(r).resolve() for r in settings.allowed_local_roots]
    if not path:
        if roots:
            return {"path": None, "parent": None, "directories": [{"name": str(r), "path": str(r)} for r in roots]}
        home = Path.home()
        drives = []
        if os.name == "nt":
            drives = [f"{d}:\\" for d in "CDEFGHIJ" if Path(f"{d}:\\").exists()]
        return {"path": None, "parent": None,
                "directories": [{"name": "Home", "path": str(home)}] + [{"name": d, "path": d} for d in drives]}
    p = Path(path).expanduser()
    try:
        p = p.resolve(strict=True)
    except OSError:
        raise NotFound("Folder not found")
    if roots and not any(p == r or r in p.parents for r in roots):
        raise AppError("Outside the allowed roots", status_code=403)
    if not p.is_dir():
        raise AppError("Not a directory")
    dirs = []
    try:
        for child in sorted(p.iterdir(), key=lambda c: c.name.lower()):
            if child.is_dir() and not child.name.startswith(".") and not child.is_symlink():
                dirs.append({"name": child.name, "path": str(child)})
    except PermissionError:
        raise AppError("Permission denied", status_code=403)
    markers = [m for m in (".git", "package.json", "pyproject.toml", "requirements.txt", "go.mod", "Cargo.toml", "pom.xml") if (p / m).exists()]
    parent = str(p.parent) if p.parent != p else None
    return {"path": str(p), "parent": parent, "directories": dirs[:500], "project_markers": markers}
