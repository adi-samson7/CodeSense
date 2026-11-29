"""Background indexing worker (in-process thread pool with persisted job state).

Pipeline per job: fetch → scan → diff → parse changed → build graph (whole repo, from persisted
extractions) → sync graph store + symbol table → chunk & embed changed files → finalize.
"""
from __future__ import annotations

import logging
import threading
import traceback
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import delete, select

from app.core.app_settings import get_section
from app.core.config import get_settings
from app.core.secrets import decrypt
from app.database.session import SessionLocal
from app.graph.builder import FileRecord, build_graph
from app.graph.model import NODE_KINDS
from app.graph.store import get_graph_store
from app.ingestion import importers
from app.ingestion.languages import CODE_LANGUAGES, display_language
from app.ingestion.scanner import diff_hashes, scan_repository
from app.models.entities import CodeChunk, CodeSymbol, IndexedFile, IndexingJob, Repository
from app.parsers import parse_file
from app.parsers.base import FileExtraction
from app.retrieval import bm25, embeddings, vector_store
from app.retrieval.chunker import build_chunks

log = logging.getLogger(__name__)

SYMBOL_NODE_KINDS = {"Function", "Method", "Class", "Interface", "DatabaseModel", "Test", "Variable",
                     "ApiEndpoint", "DatabaseTable", "Package"}


class Cancelled(Exception):
    pass


class JobManager:
    def __init__(self) -> None:
        self._pool = ThreadPoolExecutor(max_workers=max(1, get_settings().index_workers), thread_name_prefix="indexer")
        self._cancel: set[str] = set()
        self._active: dict[str, str] = {}  # repo_id -> job_id
        self._lock = threading.Lock()

    def submit(self, repo_id: str, *, full: bool = False, attempt: int = 1) -> IndexingJob:
        with self._lock:
            if repo_id in self._active:
                with SessionLocal() as db:
                    job = db.get(IndexingJob, self._active[repo_id])
                    if job and job.status in {"queued", "running"}:
                        return job
            with SessionLocal() as db:
                job = IndexingJob(repo_id=repo_id, full=full, attempt=attempt, status="queued", phase="queued",
                                  message="Waiting for a worker")
                db.add(job)
                repo = db.get(Repository, repo_id)
                if repo:
                    repo.status = "indexing"
                    repo.error = None
                db.commit()
                db.refresh(job)
            self._active[repo_id] = job.id
        self._pool.submit(self._run, job.id)
        return job

    def cancel(self, job_id: str) -> bool:
        with SessionLocal() as db:
            job = db.get(IndexingJob, job_id)
            if not job or job.status not in {"queued", "running"}:
                return False
        self._cancel.add(job_id)
        return True

    def is_active(self, repo_id: str) -> bool:
        return repo_id in self._active

    # ------------------------------------------------------------------ internals
    def _update(self, job_id: str, **fields) -> None:
        if job_id in self._cancel and fields.get("status") not in {"cancelled", "failed", "completed", "completed_with_warnings"}:
            raise Cancelled()
        with SessionLocal() as db:
            job = db.get(IndexingJob, job_id)
            if job is None:
                return
            for k, v in fields.items():
                setattr(job, k, v)
            db.commit()

    def _run(self, job_id: str) -> None:
        with SessionLocal() as db:
            job = db.get(IndexingJob, job_id)
            repo_id, full, attempt = job.repo_id, job.full, job.attempt
        try:
            self._update(job_id, status="running", started_at=datetime.now(timezone.utc), phase="starting", progress=0.01)
            stats = Indexer(repo_id, job_id, self._update, full=full).run()
            status = "completed_with_warnings" if stats.get("warnings") else "completed"
            self._update(job_id, status=status, phase="done", progress=1.0, stats=stats,
                         message="Indexing finished", finished_at=datetime.now(timezone.utc))
        except Cancelled:
            self._cancel.discard(job_id)
            self._update(job_id, status="cancelled", phase="cancelled", message="Cancelled by user",
                         finished_at=datetime.now(timezone.utc))
            self._set_repo(repo_id, "cancelled", "Indexing was cancelled; re-index to complete")
        except Exception as exc:
            log.exception("Indexing job %s failed", job_id)
            transient = not isinstance(exc, (importers.ImportErrorApp, ValueError))
            self._update(job_id, status="failed", phase="failed", error=f"{type(exc).__name__}: {exc}",
                         message=traceback.format_exc(limit=3)[-1500:], finished_at=datetime.now(timezone.utc))
            self._set_repo(repo_id, "failed", f"{type(exc).__name__}: {exc}")
            if transient and attempt < 2:
                log.info("Retrying job for repo %s (attempt %s)", repo_id, attempt + 1)
                with self._lock:
                    self._active.pop(repo_id, None)
                self.submit(repo_id, full=full, attempt=attempt + 1)
                return
        finally:
            with self._lock:
                if self._active.get(repo_id) == job_id:
                    self._active.pop(repo_id, None)

    @staticmethod
    def _set_repo(repo_id: str, status: str, error: str | None) -> None:
        with SessionLocal() as db:
            repo = db.get(Repository, repo_id)
            if repo:
                repo.status = status
                repo.error = error
                db.commit()


def recover_interrupted_jobs() -> int:
    """Called at startup: jobs left running by a crash are marked failed, repos updated."""
    n = 0
    with SessionLocal() as db:
        for job in db.scalars(select(IndexingJob).where(IndexingJob.status.in_(["queued", "running"]))):
            job.status = "failed"
            job.phase = "failed"
            job.error = "Interrupted by server restart"
            job.finished_at = datetime.now(timezone.utc)
            n += 1
        for repo in db.scalars(select(Repository).where(Repository.status == "indexing")):
            repo.status = "failed" if repo.index_version == 0 else "ready"
            repo.error = "Indexing was interrupted by a restart; re-index to refresh" if repo.index_version == 0 else repo.error
        db.commit()
    return n


class Indexer:
    def __init__(self, repo_id: str, job_id: str, update, full: bool = False):
        self.repo_id = repo_id
        self.job_id = job_id
        self.update = update
        self.full = full
        self.idx_cfg = get_section("indexing")
        self.models = get_section("models")
        self.warnings: list[str] = []

    def progress(self, phase: str, frac: float, message: str) -> None:
        self.update(self.job_id, phase=phase, progress=round(min(max(frac, 0.0), 0.99), 3), message=message)

    def run(self) -> dict:
        with SessionLocal() as db:
            repo = db.get(Repository, self.repo_id)
            if repo is None:
                raise ValueError("Repository no longer exists")
            root = Path(repo.local_path)
            source_type, branch, token_enc = repo.source_type, repo.branch, repo.encrypted_token
            excludes = list(repo.exclude_patterns or []) + list(self.idx_cfg.get("global_excludes") or [])
            version = repo.index_version + 1
            prev_embed_model = (repo.stats or {}).get("embedding_model")

        # 1. fetch
        if source_type == "github" and (root / ".git").exists() and version > 1:
            self.progress("fetching", 0.02, f"Fetching latest {branch or 'default branch'} from GitHub")
            token = decrypt(token_enc) if token_enc else None
            importers.update_github(root, branch or importers.current_branch(root) or "main", token)
        if not root.is_dir():
            raise ValueError(f"Repository folder is missing: {root}")

        # 2. scan
        self.progress("scanning", 0.05, "Scanning files")
        scan = scan_repository(root, max_file_size_kb=int(self.idx_cfg["max_file_size_kb"]), extra_excludes=excludes,
                               respect_gitignore=bool(self.idx_cfg.get("respect_gitignore", True)))
        current = {f.path: f.sha256 for f in scan.files}
        by_path = {f.path: f for f in scan.files}
        with SessionLocal() as db:
            previous = {r.path: r.sha256 for r in db.scalars(select(IndexedFile).where(IndexedFile.repo_id == self.repo_id))}
        embed_model = self.models["embedding_model"]
        reembed_all = self.full or (prev_embed_model is not None and prev_embed_model != embed_model)
        changes = diff_hashes({} if self.full else previous, current)
        if self.full:
            changes.deleted = [p for p in previous if p not in current]
        to_parse = changes.changed
        self.progress("scanning", 0.08, f"{len(current)} files · +{len(changes.added)} ~{len(changes.modified)} −{len(changes.deleted)}")

        # 3. parse changed files (no DB transaction is held while parsing / reporting progress)
        parsed: list[tuple[str, object, FileExtraction, str, str | None, int]] = []
        for i, path in enumerate(to_parse):
            if i % 25 == 0:
                self.progress("parsing", 0.08 + 0.32 * (i / max(len(to_parse), 1)), f"Parsing {path}")
            f = by_path[path]
            try:
                text = f.abs_path.read_text(encoding="utf-8", errors="replace")
                err = None
            except OSError as exc:
                text, err = "", str(exc)
            ex = parse_file(text, path, f.language) if text else FileExtraction(language=f.language or "unknown")
            status = "error" if err else ("parsed" if (f.language in CODE_LANGUAGES or ex.symbols) else "text")
            if ex.errors and not ex.symbols and f.language in CODE_LANGUAGES:
                status = "error"
            lines = text.count("\n") + (1 if text and not text.endswith("\n") else 0)
            parsed.append((path, f, ex, status, err, lines))
        self.progress("parsing", 0.40, f"Parsed {len(parsed)} changed file(s)")
        with SessionLocal() as db:
            if changes.deleted:
                for i in range(0, len(changes.deleted), 400):
                    db.execute(delete(IndexedFile).where(IndexedFile.repo_id == self.repo_id,
                                                         IndexedFile.path.in_(changes.deleted[i:i + 400])))
            existing: dict[str, IndexedFile] = {}
            for i in range(0, len(to_parse), 400):
                existing.update({r.path: r for r in db.scalars(select(IndexedFile).where(
                    IndexedFile.repo_id == self.repo_id, IndexedFile.path.in_(to_parse[i:i + 400])))})
            for path, f, ex, status, err, lines in parsed:
                row = existing.get(path) or IndexedFile(repo_id=self.repo_id, path=path)
                row.language, row.sha256, row.size = f.language, f.sha256, f.size
                row.line_count = lines
                row.status, row.error = status, err or ("; ".join(ex.errors)[:500] if ex.errors else None)
                row.indexed_version = version
                row.meta = {"extraction": ex.to_dict()}
                if path not in existing:
                    db.add(row)
            db.commit()

        # 4. graph (whole repo from persisted extractions — resolution is global, parsing was selective)
        self.progress("graph", 0.42, "Building knowledge graph and resolving references")
        records: list[FileRecord] = []
        extractions: dict[str, FileExtraction] = {}
        with SessionLocal() as db:
            repo_name = db.get(Repository, self.repo_id).name
            for row in db.scalars(select(IndexedFile).where(IndexedFile.repo_id == self.repo_id)):
                ex = FileExtraction.from_dict((row.meta or {}).get("extraction") or {"language": row.language})
                extractions[row.path] = ex
                records.append(FileRecord(row.path, row.language, row.line_count, ex))
        graph = build_graph(self.repo_id, repo_name, records)
        store = get_graph_store()
        graph_stats = store.sync(self.repo_id, graph)
        self.progress("graph", 0.50, f"Graph: {len(graph.nodes)} nodes, {len(graph.edges)} edges")

        # dependency invalidation report: files importing changed/deleted files
        changed_ids = {n.id for n in graph.nodes.values() if n.kind == "File" and n.file_path in set(changes.changed)}
        dependents = {graph.nodes[e.source].file_path for e in graph.edges.values()
                      if e.type == "IMPORTS" and e.target in changed_ids and graph.nodes[e.source].kind == "File"}
        dependents -= set(changes.changed)

        # symbols table (derived from graph; diff-upsert)
        symbol_ids_by_file: dict[str, dict[str, str]] = {}
        with SessionLocal() as db:
            existing_syms = {s.id: s for s in db.scalars(select(CodeSymbol).where(CodeSymbol.repo_id == self.repo_id))}
            keep = set()
            for n in graph.nodes.values():
                if n.kind not in SYMBOL_NODE_KINDS or not n.file_path:
                    continue
                p = n.props
                qn = p.get("qualified_name") or n.name
                symbol_ids_by_file.setdefault(n.file_path, {}).setdefault(qn, n.id)
                keep.add(n.id)
                fields = dict(repo_id=self.repo_id, file_path=n.file_path, name=n.name[:255], qualified_name=qn,
                              kind=n.kind, language=p.get("language"), start_line=p.get("start_line") or 1,
                              end_line=p.get("end_line") or p.get("start_line") or 1, signature=p.get("signature"),
                              docstring=p.get("doc"), parent_id=None,
                              meta={k: v for k, v in p.items() if k not in {"signature", "doc", "qualified_name"}})
                row = existing_syms.get(n.id)
                if row is None:
                    db.add(CodeSymbol(id=n.id, **fields))
                else:
                    for k, v in fields.items():
                        setattr(row, k, v)
            stale = [sid for sid in existing_syms if sid not in keep]
            for i in range(0, len(stale), 500):
                db.execute(delete(CodeSymbol).where(CodeSymbol.id.in_(stale[i:i + 500])))
            # parent links for methods
            for e in graph.edges.values():
                if e.type == "DEFINES" and e.target in keep and e.source in keep:
                    row = db.get(CodeSymbol, e.target)
                    if row is not None:
                        row.parent_id = e.source
            db.commit()

        # 5. chunks + embeddings (selective)
        files_to_chunk = list(current.keys()) if reembed_all else to_parse
        stale_files = list(set(changes.deleted) | set(files_to_chunk))
        with SessionLocal() as db:
            for i in range(0, len(stale_files), 400):
                db.execute(delete(CodeChunk).where(CodeChunk.repo_id == self.repo_id, CodeChunk.file_path.in_(stale_files[i:i + 400])))
            db.commit()
        vectors_ok = True
        try:
            if reembed_all:
                vector_store.delete_collection(self.repo_id)
            else:
                vector_store.delete_files(self.repo_id, stale_files)
        except Exception as exc:
            vectors_ok = False
            self.warnings.append(f"Vector store unavailable: {exc}")

        all_chunks = []
        max_lines = int(self.idx_cfg["chunk_max_lines"])
        for path in files_to_chunk:
            f = by_path.get(path)
            if f is None:
                continue
            try:
                text = f.abs_path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            all_chunks.extend(build_chunks(self.repo_id, path, f.language, text, extractions[path],
                                           symbol_ids_by_file.get(path, {}), max_lines))
        with SessionLocal() as db:
            seen = set()
            for ch in all_chunks:
                if ch.id in seen:
                    continue
                seen.add(ch.id)
                db.add(CodeChunk(id=ch.id, repo_id=self.repo_id, file_path=ch.file_path, language=ch.language,
                                 symbol_id=ch.symbol_id, symbol_name=ch.symbol_name, symbol_type=ch.symbol_type,
                                 parent_symbol=ch.parent_symbol, start_line=ch.start_line, end_line=ch.end_line,
                                 content=ch.content, related=ch.related, index_version=version))
            db.commit()
        all_chunks = [c for c in {c.id: c for c in all_chunks}.values()]
        embedded = 0
        if all_chunks and vectors_ok:
            batch = int(self.idx_cfg.get("embedding_batch_size") or 32)
            try:
                self.progress("embedding", 0.55, f"Loading embedding model {embed_model}")
                dim = embeddings.embedding_dimension(embed_model)
                vector_store.ensure_collection(self.repo_id, dim)
                for i in range(0, len(all_chunks), batch):
                    part = all_chunks[i:i + batch]
                    vecs = embeddings.embed_documents(embed_model, [c.embedding_text() for c in part], batch)
                    vector_store.upsert(self.repo_id, [
                        (c.id, v, {"file_path": c.file_path, "language": c.language, "symbol_type": c.symbol_type,
                                   "symbol_name": c.symbol_name, "start_line": c.start_line, "end_line": c.end_line})
                        for c, v in zip(part, vecs)])
                    embedded += len(part)
                    self.progress("embedding", 0.55 + 0.4 * (embedded / len(all_chunks)), f"Embedded {embedded}/{len(all_chunks)} chunks")
            except embeddings.ModelUnavailable as exc:
                self.warnings.append(f"Embeddings skipped (semantic search disabled until re-index): {exc}")
            except Cancelled:
                raise
            except Exception as exc:
                log.exception("embedding failed")
                self.warnings.append(f"Embedding failed: {exc}")
        bm25.invalidate(self.repo_id)

        # 6. finalize
        self.progress("finalizing", 0.97, "Updating repository statistics")
        with SessionLocal() as db:
            repo = db.get(Repository, self.repo_id)
            files = db.scalars(select(IndexedFile).where(IndexedFile.repo_id == self.repo_id)).all()
            lang_counts = Counter(display_language(f.language) for f in files)
            lang_lines: Counter = Counter()
            for f in files:
                lang_lines[display_language(f.language)] += f.line_count
            kinds = Counter(n.kind for n in graph.nodes.values())
            repo.languages = {k: {"files": v, "lines": lang_lines[k]} for k, v in lang_counts.most_common()}
            repo.file_count = len(files)
            repo.function_count = kinds["Function"] + kinds["Method"]
            repo.class_count = kinds["Class"] + kinds["Interface"] + kinds["DatabaseModel"]
            repo.module_count = kinds["Module"]
            total_chunks = db.query(CodeChunk).filter(CodeChunk.repo_id == self.repo_id).count()
            repo.stats = {
                "nodes": {k: kinds[k] for k in NODE_KINDS if kinds[k]},
                "edges": dict(Counter(e.type for e in graph.edges.values())),
                "endpoints": kinds["ApiEndpoint"], "tests": kinds["Test"], "db_models": kinds["DatabaseModel"],
                "chunks": total_chunks, "lines": sum(f.line_count for f in files),
                "embedding_model": embed_model if embedded or (prev_embed_model == embed_model) else prev_embed_model,
                "vectors_indexed": embedded,
                "skipped": dict(scan.skipped), "parse_errors": sum(1 for f in files if f.status == "error"),
                "last_changes": changes.as_dict(), "dependents_invalidated": sorted(dependents)[:50],
                "graph_sync": graph_stats, "warnings": self.warnings,
            }
            repo.index_version = version
            repo.last_indexed_at = datetime.now(timezone.utc)
            repo.status = "ready"
            repo.error = "; ".join(self.warnings) if self.warnings else None
            db.commit()
        return {"changes": changes.as_dict(), "parsed": len(to_parse), "chunks_embedded": embedded,
                "chunks_created": len(all_chunks), "graph": graph_stats, "warnings": self.warnings,
                "dependents_invalidated": len(dependents), "version": version, "skipped": dict(scan.skipped)}


_manager: JobManager | None = None


def get_job_manager() -> JobManager:
    global _manager
    if _manager is None:
        _manager = JobManager()
    return _manager
