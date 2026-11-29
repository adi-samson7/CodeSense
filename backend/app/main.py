"""CodeSense API entrypoint: ``uvicorn app.main:app --reload``."""
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api import analysis, chat, graph, repositories, settings as settings_api
from app.core.config import get_settings
from app.core.errors import install_error_handlers
from app.core.logging import configure_logging
from app.database.session import init_db

log = logging.getLogger("codesense")


@asynccontextmanager
async def lifespan(_: FastAPI):
    s = get_settings()
    configure_logging(s.log_level)
    init_db()
    from app.analysis.evaluation import seed_builtin_questions
    from app.workers.indexer import recover_interrupted_jobs

    n = recover_interrupted_jobs()
    if n:
        log.warning("Marked %d interrupted indexing job(s) as failed", n)
    seed_builtin_questions()
    log.info("CodeSense ready · data=%s · graph=%s · vectors=%s", s.data_dir, s.graph_backend,
             s.qdrant_url or "embedded")
    yield


def create_app() -> FastAPI:
    s = get_settings()
    app = FastAPI(title="CodeSense API", version="1.0.0", lifespan=lifespan,
                  description="Codebase intelligence: AST analysis, knowledge graph and hybrid GraphRAG.")
    app.add_middleware(CORSMiddleware, allow_origins=s.cors_origins, allow_credentials=True,
                       allow_methods=["*"], allow_headers=["*"])
    install_error_handlers(app)
    for r in (repositories.router, repositories.fs_router, graph.router, chat.router, analysis.router, settings_api.router):
        app.include_router(r)
    return app


app = create_app()
