"""Context assembly, grounding prompt and citation validation."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

from sqlalchemy import select

from app.database.session import SessionLocal
from app.models.entities import CodeSymbol, IndexedFile
from app.retrieval.hybrid import RetrievalResult

SYSTEM_PROMPT = """You are CodeSense, a software engineering assistant analysing the repository "{repo}".
Answer ONLY from the numbered SOURCES (code excerpts) and GRAPH FACTS (relationships extracted by static analysis) provided in the user message.

Rules:
1. Cite every factual statement about the code with markers such as [S1] or [F2]. Only use markers that exist in the message. Put the marker right after the claim.
2. Graph facts with resolution "exact" or "qualified" are verified by static analysis. Facts with resolution "heuristic" are inferred: say so when you rely on them. Cite a graph fact only for the exact relationship it states (same two symbols, same relation); never use it to support a different relationship.
3. Clearly separate certainty levels. Prefix a sentence with "Inferred:" when it is your conclusion from the code but not stated directly, and "Speculative:" when it is a guess (for example about runtime behaviour, configuration or code not shown). Static analysis cannot see dynamic dispatch or runtime values.
4. If the sources are not sufficient, say "The retrieved context is insufficient to answer this fully" and state what is missing. Never invent files, functions, endpoints or behaviour.
5. Refer to code locations as `path/to/file.py:42`. Use concise Markdown (headings, bullet lists, short code blocks only when they help)."""


@dataclass
class AssembledContext:
    system: str
    user_block: str
    sources: list[dict[str, Any]]  # S-markers
    facts: list[dict[str, Any]]  # F-markers
    source_text: dict[str, str] = field(default_factory=dict)  # marker -> full chunk text (server side only)


def assemble(repo_name: str, question: str, result: RetrievalResult, *, char_budget: int = 18000,
             extra_instructions: str | None = None, extra_context: str | None = None) -> AssembledContext:
    sources: list[dict[str, Any]] = []
    blocks: list[str] = []
    used = 0
    per_chunk = max(800, min(3000, char_budget // max(len(result.chunks), 1)))
    for c in result.chunks:
        code = c.content if len(c.content) <= per_chunk else c.content[:per_chunk] + "\n… (truncated)"
        if used + len(code) > char_budget and sources:
            break
        used += len(code)
        sid = f"S{len(sources) + 1}"
        label = f"{c.symbol_type} {c.parent_symbol + '.' if c.parent_symbol and c.symbol_name and not (c.symbol_name or '').startswith(c.parent_symbol) else ''}{c.symbol_name}" if c.symbol_name else c.symbol_type
        blocks.append(f"[{sid}] {c.file_path}:{c.start_line}-{c.end_line} ({label})\n```{c.language or ''}\n{code}\n```")
        sources.append({
            "marker": sid, "chunk_id": c.id, "file_path": c.file_path, "start_line": c.start_line,
            "end_line": c.end_line, "symbol": c.symbol_name, "symbol_type": c.symbol_type,
            "excerpt": "\n".join(c.content.splitlines()[:8]), "retrieval": c.ranks, "graph_reason": c.graph_reason,
            "symbol_id": c.symbol_id,
        })
    facts: list[dict[str, Any]] = []
    fact_lines = []
    for f in result.graph_facts[:30]:
        fid = f"F{len(facts) + 1}"
        loc = f"{f['file_path']}:{f['line']}" if f.get("file_path") and f.get("line") else (f.get("file_path") or "")
        fact_lines.append(f"[{fid}] {f['source_kind']} {f['source']} —{f['type']}→ {f['target_kind']} {f['target']} ({loc}; resolution={f.get('resolution')})")
        facts.append({**f, "marker": fid})
    parts = [f"QUESTION:\n{question}"]
    if extra_context:
        parts.append(extra_context)
    parts.append("SOURCES:\n" + ("\n\n".join(blocks) if blocks else "(no code retrieved)"))
    parts.append("GRAPH FACTS:\n" + ("\n".join(fact_lines) if fact_lines else "(none)"))
    if extra_instructions:
        parts.append(extra_instructions)
    source_text = {s["marker"]: c.content for s, c in zip(sources, result.chunks)}
    return AssembledContext(system=SYSTEM_PROMPT.format(repo=repo_name), user_block="\n\n".join(parts),
                            sources=sources, facts=facts, source_text=source_text)


MARKER_GROUP = re.compile(r"\[((?:\s*[SF]\d+\s*[,;]?)+)\]")
PATH_MENTION = re.compile(r"`?([\w./-]+\.(?:py|ts|tsx|js|jsx|java|go|rs|c|h|cpp|hpp|cs|php|rb|sql|ya?ml|json|html|css|md))(?::\d+)?`?")
BACKTICK = re.compile(r"`([A-Za-z_][\w.]*)(?:\(\))?`")
INSUFFICIENT = re.compile(r"insufficient|not enough (information|context)|cannot determine|not (shown|present|included) in the (provided|retrieved)", re.I)


def validate_citations(repo_id: str, answer: str, ctx: AssembledContext) -> tuple[list[dict], dict[str, Any]]:
    valid_s = {s["marker"]: s for s in ctx.sources}
    valid_f = {f["marker"]: f for f in ctx.facts}
    used_s: list[str] = []
    used_f: list[str] = []
    invalid: list[str] = []
    for m in MARKER_GROUP.finditer(answer):
        for tok in re.findall(r"[SF]\d+", m.group(1)):
            if tok in valid_s:
                if tok not in used_s:
                    used_s.append(tok)
            elif tok in valid_f:
                if tok not in used_f:
                    used_f.append(tok)
            else:
                invalid.append(tok)

    paragraphs = [p for p in re.split(r"\n\s*\n", re.sub(r"```.*?```", "", answer, flags=re.S)) if len(p.strip()) > 60]
    cited = [p for p in paragraphs if MARKER_GROUP.search(p)]
    coverage = round(len(cited) / len(paragraphs), 2) if paragraphs else None

    with SessionLocal() as db:
        known_paths = set(db.scalars(select(IndexedFile.path).where(IndexedFile.repo_id == repo_id)))
        mentioned_syms = {m.group(1).split(".")[-1] for m in BACKTICK.finditer(answer)}
        known_syms = set(db.scalars(select(CodeSymbol.name).where(CodeSymbol.repo_id == repo_id,
                                                                  CodeSymbol.name.in_(list(mentioned_syms))))) if mentioned_syms else set()
    unknown_paths = []
    for m in PATH_MENTION.finditer(answer):
        p = m.group(1).lstrip("./")
        if p not in known_paths and not any(k.endswith("/" + p) or k == p for k in known_paths):
            unknown_paths.append(p)
    context_text = " ".join(s["excerpt"] for s in ctx.sources) + " ".join(f"{f['source']} {f['target']}" for f in ctx.facts)
    unknown_syms = [s for s in mentioned_syms if s not in known_syms and s not in context_text and len(s) > 2
                    and not re.match(r"^(true|false|null|none|self|this|str|int|dict|list)$", s, re.I)]

    with SessionLocal() as db:
        candidates = {m.group(0) for m in CODE_IDENT.finditer(re.sub(r"```.*?```", "", answer, flags=re.S))} | mentioned_syms
        repo_names = set(db.scalars(select(CodeSymbol.name).where(CodeSymbol.repo_id == repo_id,
                                                                  CodeSymbol.name.in_(list(candidates))))) if candidates else set()
    mismatches = check_consistency(answer, ctx, repo_names | {_short(f["source"]) for f in ctx.facts} | {_short(f["target"]) for f in ctx.facts})
    suspect = sorted({m["marker"] for m in mismatches})

    citations = [{**valid_s[m], "kind": "source"} for m in used_s] + [{**valid_f[m], "kind": "graph_fact"} for m in used_f]
    report = {
        "valid_markers": used_s + used_f,
        "invalid_markers": sorted(set(invalid)),
        "citation_coverage": coverage,
        "unknown_paths": sorted(set(unknown_paths))[:20],
        "unverified_symbols": sorted(unknown_syms)[:20],
        "declared_insufficient": bool(INSUFFICIENT.search(answer)),
        "sources_available": len(ctx.sources),
        "facts_available": len(ctx.facts),
        "inferred_statements": len(re.findall(r"\bInferred:", answer)),
        "speculative_statements": len(re.findall(r"\bSpeculative:", answer)),
        "mismatched_citations": mismatches[:20],
        "suspect_markers": suspect,
    }
    report["status"] = "ok" if not invalid and not unknown_paths and not mismatches else "warnings"
    return citations, report


CODE_IDENT = re.compile(r"\b(?:[a-z]+_[a-z0-9_]+|[a-z]+[A-Z][A-Za-z0-9]*|[A-Z][a-z0-9]+[A-Z][A-Za-z0-9]*)\b")
RELATION_VERB = re.compile(r"\b(call|calls|called|calling|invoke[sd]?|use[sd]?|using|import[sed]*|extend[sed]*|implement[sed]*|"
                           r"handle[sd]?|read[s]?|write[s]?|written|test[sed]*|depend[sed]*|reference[sd]?)\b", re.I)
SENTENCE = re.compile(r"(?<=[.!?])\s+|\n+")


def _short(name: str) -> str:
    return name.split(".")[-1] if " " not in name else name


def check_consistency(answer: str, ctx: AssembledContext, known: set[str]) -> list[dict[str, str]]:
    """Flag citations whose cited evidence does not mention what the sentence claims.

    - A sentence citing graph facts must mention at least one endpoint of a cited fact (the previous
      sentence counts, since models often cite in a follow-up sentence).
    - A code symbol named in a sentence must appear in a cited source or be an endpoint of a cited
      fact when the sentence asserts a relationship (calls/uses/imports/...)."""
    facts = {f["marker"]: f for f in ctx.facts}
    texts = ctx.source_text
    prose = re.sub(r"```.*?```", "", answer, flags=re.S)
    sentences = [s for s in SENTENCE.split(prose) if s.strip()]
    out: list[dict[str, str]] = []

    def mentions(text: str, name: str) -> bool:
        return bool(re.search(rf"(?<![\w]){re.escape(name)}(?![\w])", text))

    for i, sent in enumerate(sentences):
        markers = [tok for m in MARKER_GROUP.finditer(sent) for tok in re.findall(r"[SF]\d+", m.group(1))]
        if not markers:
            continue
        window = (sentences[i - 1] + " " if i > 0 else "") + sent
        cited_f = [facts[m] for m in markers if m in facts]
        cited_s = [m for m in markers if m in texts]
        endpoints = {n for f in cited_f for n in (f["source"], f["target"], _short(f["source"]), _short(f["target"]))}
        evidence = " ".join(texts[m] for m in cited_s)
        named = {_short(m.group(1)) for m in BACKTICK.finditer(sent)} | {m.group(0) for m in CODE_IDENT.finditer(sent)}
        named = {n for n in named if n in known}
        clean = MARKER_GROUP.sub("", sent).strip()[:240]
        if cited_f and not cited_s and not any(mentions(window, e) for e in endpoints):
            out.append({"marker": cited_f[0]["marker"], "sentence": clean,
                        "reason": f"cited fact relates {cited_f[0]['source']} → {cited_f[0]['target']}, which the sentence does not mention"})
            continue
        if not RELATION_VERB.search(sent):
            continue
        foreign = [n for n in named if n not in endpoints and not mentions(evidence, n)]
        if foreign and (cited_f or cited_s):
            out.append({"marker": markers[0], "sentence": clean,
                        "reason": f"`{foreign[0]}` is not supported by the cited {'fact' if cited_f and not cited_s else 'evidence'} ({', '.join(markers)})"})
    return out
