from __future__ import annotations

import re
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, Depends
from fastapi.responses import StreamingResponse
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from app.api.deps import get_ready_repo, get_repo
from app.core.app_settings import CLOUD_PROVIDERS
from app.core.errors import AppError, NotFound
from app.database.session import SessionLocal, get_db
from app.llm.providers import Message, get_llm
from app.models.entities import ChatMessage, ChatSession, Repository
from app.rag.context import assemble
from app.rag.streaming import sse, stream_grounded
from app.retrieval.hybrid import HybridRetriever

router = APIRouter(prefix="/api/repositories/{repo_id}", tags=["search", "chat"])


class SearchFilters(BaseModel):
    language: list[str] | None = None
    symbol_type: list[str] | None = None
    path_prefix: str | None = None


class SearchRequest(BaseModel):
    query: str = Field(..., min_length=1, max_length=2000)
    mode: Literal["hybrid", "vector", "keyword", "graph"] = "hybrid"
    top_k: int = Field(10, ge=1, le=50)
    filters: SearchFilters | None = None
    rerank: bool | None = None


@router.post("/search")
async def search(req: SearchRequest, repo: Repository = Depends(get_ready_repo)):
    retriever = HybridRetriever(repo)
    res = await run_in_threadpool(retriever.retrieve, req.query, mode=req.mode, top_k=req.top_k,
                                  filters=req.filters.model_dump(exclude_none=True) if req.filters else None,
                                  rerank=req.rerank)
    return res.as_dict()


# ------------------------------------------------------------------ sessions

def _session_dict(s: ChatSession) -> dict:
    return {"id": s.id, "repo_id": s.repo_id, "title": s.title, "created_at": s.created_at.isoformat(),
            "updated_at": s.updated_at.isoformat()}


def _message_dict(m: ChatMessage) -> dict:
    return {"id": m.id, "role": m.role, "content": m.content, "citations": m.citations or [], "meta": m.meta or {},
            "created_at": m.created_at.isoformat()}


class SessionCreate(BaseModel):
    title: str | None = Field(default=None, max_length=200)


@router.get("/chat/sessions")
def list_sessions(repo: Repository = Depends(get_repo), db: Session = Depends(get_db)):
    rows = db.scalars(select(ChatSession).where(ChatSession.repo_id == repo.id).order_by(ChatSession.updated_at.desc())).all()
    return {"items": [_session_dict(s) for s in rows]}


@router.post("/chat/sessions", status_code=201)
def create_session(req: SessionCreate, repo: Repository = Depends(get_repo), db: Session = Depends(get_db)):
    s = ChatSession(repo_id=repo.id, title=req.title or "New conversation")
    db.add(s)
    db.commit()
    return _session_dict(s)


def _get_session(db: Session, repo_id: str, session_id: str) -> ChatSession:
    s = db.get(ChatSession, session_id)
    if s is None or s.repo_id != repo_id:  # repository isolation
        raise NotFound("Conversation not found")
    return s


@router.get("/chat/sessions/{session_id}")
def get_session_messages(session_id: str, repo: Repository = Depends(get_repo), db: Session = Depends(get_db)):
    s = _get_session(db, repo.id, session_id)
    return {**_session_dict(s), "messages": [_message_dict(m) for m in s.messages]}


@router.patch("/chat/sessions/{session_id}")
def rename_session(session_id: str, req: SessionCreate, repo: Repository = Depends(get_repo), db: Session = Depends(get_db)):
    s = _get_session(db, repo.id, session_id)
    if req.title:
        s.title = req.title
    db.commit()
    return _session_dict(s)


@router.delete("/chat/sessions/{session_id}", status_code=204)
def delete_session(session_id: str, repo: Repository = Depends(get_repo), db: Session = Depends(get_db)):
    db.delete(_get_session(db, repo.id, session_id))
    db.commit()


@router.delete("/chat/sessions/{session_id}/messages", status_code=204)
def clear_session(session_id: str, repo: Repository = Depends(get_repo), db: Session = Depends(get_db)):
    s = _get_session(db, repo.id, session_id)
    for m in list(s.messages):
        db.delete(m)
    db.commit()


# ------------------------------------------------------------------ chat (SSE)

class ChatRequest(BaseModel):
    session_id: str | None = None
    message: str | None = Field(default=None, max_length=8000)
    regenerate: bool = False
    # edit & resend: replace this user message (and everything after it) with `message`
    edit_message_id: str | None = Field(default=None, max_length=64)
    mode: Literal["hybrid", "vector", "keyword", "graph"] = "hybrid"
    provider: str | None = None
    model: str | None = Field(default=None, max_length=200)
    top_k: int | None = Field(default=None, ge=1, le=20)


FOLLOW_UP = re.compile(r"^(and|also|what about|how about|why|it|that|this|those|they|them)\b|\b(it|that|this|them|those)\??$", re.I)


def contextualize(question: str, history: list[ChatMessage]) -> str:
    """Deterministic follow-up rewriting: short, pronoun-led questions inherit the previous question."""
    prev = next((m.content for m in reversed(history) if m.role == "user"), None)
    if prev and (len(question.split()) <= 6 or FOLLOW_UP.search(question.strip())):
        return f"{prev}\n{question}"
    return question


@router.post("/chat")
async def chat(req: ChatRequest, repo: Repository = Depends(get_ready_repo)):
    llm = get_llm("chat", provider=req.provider, model=req.model)  # raises before streaming on config errors
    with SessionLocal() as db:
        if req.session_id:
            session = _get_session(db, repo.id, req.session_id)
        else:
            session = ChatSession(repo_id=repo.id, title=(req.message or "New conversation")[:80])
            db.add(session)
            db.commit()
        history = list(session.messages)
        if req.regenerate:
            while history and history[-1].role == "assistant":
                db.delete(db.get(ChatMessage, history[-1].id))
                history.pop()
            if not history or history[-1].role != "user":
                raise AppError("Nothing to regenerate")
            question = history[-1].content
            user_message_id = history[-1].id
            history = history[:-1]
        else:
            if not req.message or not req.message.strip():
                raise AppError("Message is empty")
            question = req.message.strip()
            if req.edit_message_id:
                index = next((i for i, m in enumerate(history)
                              if m.id == req.edit_message_id and m.role == "user"), None)
                if index is None:
                    raise NotFound("The message to edit was not found in this conversation")
                for m in history[index:]:
                    db.delete(m)
                history = history[:index]
                if index == 0:
                    session.title = question[:80]
            user_message = ChatMessage(session_id=session.id, role="user", content=question)
            db.add(user_message)
            if session.title == "New conversation":
                session.title = question[:80]
        session.updated_at = datetime.now(timezone.utc)
        db.commit()
        session_id = session.id
        if not req.regenerate:
            user_message_id = user_message.id

    retrieval_query = contextualize(question, history)
    retriever = HybridRetriever(repo)
    result = await run_in_threadpool(retriever.retrieve, retrieval_query, mode=req.mode, top_k=req.top_k)
    budget = 40000 if llm.name in CLOUD_PROVIDERS else 16000
    ctx = assemble(repo.name, question, result, char_budget=budget)
    convo = [Message(m.role, m.content[:3000]) for m in history[-6:] if m.role in {"user", "assistant"}]
    meta = {"session_id": session_id, "strategy": result.strategy.as_dict(), "seeds": result.seeds,
            "timings_ms": result.timings_ms, "warnings": result.warnings, "candidate_counts": result.candidate_counts,
            "retrieval_query": retrieval_query if retrieval_query != question else None, "mode": req.mode}

    def on_done(answer: str, citations: list[dict], report: dict):
        with SessionLocal() as db:
            msg = ChatMessage(session_id=session_id, role="assistant", content=answer, citations=citations,
                              meta={**meta, "validation": report, "provider": llm.name, "model": llm.model,
                                    "sources": ctx.sources, "facts": ctx.facts})
            db.add(msg)
            s = db.get(ChatSession, session_id)
            s.updated_at = datetime.now(timezone.utc)
            db.commit()
            return {"message_id": msg.id, "session_id": session_id}

    async def gen():
        yield sse("session", {"session_id": session_id, "user_message_id": user_message_id})
        async for event in stream_grounded(llm, repo.id, ctx, history=convo, meta=meta, on_done=on_done):
            yield event

    return StreamingResponse(gen(), media_type="text/event-stream", headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"})
