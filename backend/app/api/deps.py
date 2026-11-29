from __future__ import annotations

from fastapi import Depends
from sqlalchemy.orm import Session

from app.core.errors import AppError, NotFound
from app.database.session import get_db
from app.models.entities import Repository


def get_repo(repo_id: str, db: Session = Depends(get_db)) -> Repository:
    repo = db.get(Repository, repo_id)
    if repo is None:
        raise NotFound(f"Repository {repo_id} not found")
    return repo


def get_ready_repo(repo: Repository = Depends(get_repo)) -> Repository:
    if repo.index_version == 0:
        raise AppError("Repository has not been indexed yet", status_code=409)
    return repo


def repo_dict(r: Repository) -> dict:
    return {
        "id": r.id, "name": r.name, "source_type": r.source_type, "source": r.source, "path": r.local_path,
        "branch": r.branch, "branches": [b.name for b in r.branches], "status": r.status, "error": r.error,
        "languages": r.languages or {}, "file_count": r.file_count, "function_count": r.function_count,
        "class_count": r.class_count, "module_count": r.module_count, "stats": r.stats or {},
        "index_version": r.index_version, "exclude_patterns": r.exclude_patterns or [],
        "has_token": bool(r.encrypted_token), "summary": r.summary,
        "last_indexed_at": r.last_indexed_at.isoformat() if r.last_indexed_at else None,
        "created_at": r.created_at.isoformat() if r.created_at else None,
    }
