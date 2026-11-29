"""Server-Sent Events helpers and grounded LLM streaming."""
from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator, Awaitable, Callable
from typing import Any

import httpx

from app.core.config import get_settings
from app.core.errors import AppError
from app.llm.providers import BaseProvider, Message
from app.rag.context import AssembledContext, validate_citations

log = logging.getLogger(__name__)


def sse(event: str, data: Any) -> str:
    return f"event: {event}\ndata: {json.dumps(data, default=str)}\n\n"


async def stream_grounded(
    llm: BaseProvider,
    repo_id: str,
    ctx: AssembledContext,
    *,
    history: list[Message] | None = None,
    meta: dict[str, Any] | None = None,
    on_done: Callable[[str, list[dict], dict], Awaitable[dict | None] | dict | None] | None = None,
    max_tokens: int | None = None,
) -> AsyncIterator[str]:
    """Yield SSE events: meta → token* → done (or error)."""
    yield sse("meta", {**(meta or {}), "provider": llm.name, "model": llm.model,
                       "sources": ctx.sources, "facts": ctx.facts})
    parts: list[str] = []
    try:
        async for piece in llm.stream(ctx.system, [*(history or []), Message("user", ctx.user_block)], max_tokens=max_tokens):
            parts.append(piece)
            yield sse("token", {"text": piece})
    except AppError as exc:
        yield sse("error", {"message": exc.message, "code": exc.code, "partial": "".join(parts)})
        return
    except httpx.TimeoutException:  # str(exc) is usually empty, so explain it
        log.warning("LLM stream timed out (%s/%s)", llm.name, llm.model)
        message = (f"{llm.name} ({llm.model}) did not respond in time (limit {get_settings().llm_timeout_seconds:.0f} s "
                   "without data). Retry, or pick another model in the chat bar.")
        yield sse("error", {"message": message, "code": "llm_timeout", "partial": "".join(parts)})
        return
    except Exception as exc:  # network errors etc.
        log.exception("LLM stream failed")
        yield sse("error", {"message": f"{type(exc).__name__}: {exc}", "code": "llm_error", "partial": "".join(parts)})
        return
    answer = "".join(parts)
    citations, report = validate_citations(repo_id, answer, ctx)
    extra = None
    if on_done is not None:
        res = on_done(answer, citations, report)
        extra = await res if hasattr(res, "__await__") else res
    yield sse("done", {"answer": answer, "citations": citations, "validation": report, **(extra or {})})
