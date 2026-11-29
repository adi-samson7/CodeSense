# CodeSense — Project Plan

CodeSense is a local-first codebase intelligence platform. It indexes a repository with
deterministic AST analysis, builds a per-repository knowledge graph, and answers questions
with hybrid GraphRAG (vector + BM25 + graph traversal + reranking) using a local LLM through
Ollama by default. Users may optionally add their own API key for a cloud provider
(Google Gemini, any OpenAI-compatible endpoint, or Anthropic) to run chat and analysis.

## 1. Guiding decisions

| Decision | Choice | Why |
|---|---|---|
| Default AI | Ollama (`qwen2.5:3b`), `BAAI/bge-small-en-v1.5`, `BAAI/bge-reranker-base` | Works offline, no paid API required |
| Optional AI | Gemini / OpenAI-compatible / Anthropic with user-supplied key | User request: bring-your-own key. Opt-in only, key encrypted at rest, UI warns that retrieved snippets leave the machine |
| Metadata DB | SQLite via SQLAlchemy | Zero setup, persistent in `data/application/` |
| Graph DB | **Pluggable**: `embedded` (SQLite tables + NetworkX) or `neo4j` | Neo4j needs a server (Docker). The embedded backend keeps the app runnable without Docker; both implement the same `GraphStore` interface and Neo4j is selected with `CODESENSE_GRAPH_BACKEND=neo4j` |
| Vector DB | Qdrant, embedded local mode by default (`data/embeddings/`), or a Qdrant server via `CODESENSE_QDRANT_URL` | Same client API either way |
| Parsing | Python `ast` for Python; Tree-sitter (`tree-sitter-language-pack`) for JS/TS/Java/C/C++/C#/Go/Rust/PHP/Ruby; light structural extractors for HTML/CSS/JSON/YAML/SQL | Deterministic structure, never LLM-guessed |
| Background work | In-process worker (thread pool) with persisted job rows, progress, cancellation and retry | "Lightweight local worker"; no Redis/Celery |
| Streaming | Server-Sent Events for chat and indexing progress | Simple, proxy-friendly |

## 2. Architecture

```
frontend (React/Vite/TS) ── REST + SSE ──▶ backend (FastAPI)
                                             │
     ┌───────────────┬──────────────┬────────┴─────────┬─────────────────┐
 ingestion/      parsers/        graph/            retrieval/          llm/
 scan, ignore,   python ast,     builder,          chunker, embedder,  providers: ollama,
 hash, import    tree-sitter,    resolver,         qdrant, bm25,       gemini, openai-compat,
 (local/zip/git) config files    store (embedded   graph retrieval,    anthropic
                                 | neo4j),         RRF fusion,
                                 analytics (nx)    reranker
     └────────────── workers/ (index jobs) ─────────┘        rag/ (classify → retrieve → assemble
                                                              → generate → validate citations)
                                             analysis/ impact, execution flow, bug investigation,
                                                       documentation, architecture health, eval lab
 storage: SQLite (metadata, symbols, edges mirror) · Qdrant (chunks) · Graph store
```

### Repository isolation
Every row, node, edge and vector carries `repo_id`. Qdrant uses one collection per repository
(`repo_<id>`); the graph store scopes every query by `repo_id`; SQLite rows have FK + filters.
Deleting a repository removes all three.

### Stable identifiers
`symbol_id = sha1(repo_id | kind | file_path | qualified_name)`. File ids derive from path.
Re-indexing the same code produces identical ids, so updates are upserts and stale ids are deletes.

### Incremental indexing
1. Scan → `{path: sha256}`; compare with `IndexedFile` rows → added / modified / deleted / unchanged.
2. Delete symbols, chunks (by `file_path` filter) and graph nodes/edges owned by modified+deleted files.
3. Parse only added+modified files.
4. **Dependency invalidation**: files whose unresolved/resolved references pointed into changed
   files are re-resolved (call/import resolution re-runs over the whole symbol table, which is cheap
   and deterministic; only re-parsing and re-embedding are selective).
5. Embed only new chunks; bump `index_version`.

### Call resolution (confidence levels)
`exact` (same file / explicit import of the name), `qualified` (module.attr or self.method resolved
through the symbol table), `heuristic` (unique name match across repo) and `unresolved` (kept as a
`CALLS` edge to an `ExternalSymbol`/unresolved node with confidence 0). Nothing is reported as
verified unless confidence is `exact` or `qualified`.

### Retrieval pipeline
question → rule-based query classifier (intent + extracted symbol names) → strategy
(weights for vector / bm25 / graph, hop count) → parallel retrieval → Reciprocal Rank Fusion
(k=60) → cross-encoder rerank (optional) → context assembly with numbered sources `[S1]…`
→ LLM generation (stream) → citation validation (every `[Sn]` must map to a retrieved chunk;
unknown citations are flagged) → response with citations (path, lines, symbol, excerpt).

## 3. Phases

1. Foundation — config, logging, SQLite, health checks for Ollama/Qdrant/graph, app shell.
2. Ingestion — local/ZIP/GitHub import, scanning, ignore rules, secret exclusion, hashing, jobs.
3. AST + graph — extractors, resolution, graph store (embedded + Neo4j), analytics.
4. RAG — chunking, embeddings, Qdrant, BM25, graph retrieval, RRF, rerank, classification.
5. Chat — streaming, sessions, citations, regenerate.
6. Graph explorer — Cytoscape views, lazy expansion, filters, path highlight, minimap, export.
7. Intelligence — impact analysis, execution flow, bug investigation, docs, architecture health.
8. Evaluation & polish — eval lab, tests, Docker Compose, docs.

## 4. Known limitations (documented, not hidden)
- Static analysis cannot see dynamic dispatch, reflection, DI containers or runtime-built names;
  such edges are `unresolved` or `heuristic`.
- Tree-sitter extraction for non-Python languages is structural (definitions, imports, calls,
  inheritance) without type inference.
- The embedded graph backend is intended for single-user local use; Neo4j is recommended for
  very large repositories.
