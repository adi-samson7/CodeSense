# CodeSense

**Codebase intelligence with AST analysis, a code knowledge graph and hybrid GraphRAG — local-first.**

CodeSense indexes a repository with deterministic parsers (Python `ast` + Tree-sitter), builds a
per-repository knowledge graph of files, modules, functions, classes, endpoints, database models and
their relationships, and answers questions with hybrid retrieval (vector + BM25 + graph traversal +
reranking). Every answer is cited, and citations are checked after generation.

By default everything runs on your machine through **Ollama** and local Sentence-Transformers models.
You can also **add your own API key** for **Google Gemini**, any **OpenAI-compatible** endpoint
(OpenAI, OpenRouter, Groq, Together, Mistral, LM Studio, vLLM…) or **Anthropic**. That is opt-in, the
key is stored encrypted, and you must explicitly consent before code context is sent anywhere.

## Features

| Area | What it does |
|---|---|
| Repositories | Import a local folder (server-side folder browser), a ZIP (safe extraction), or GitHub (public or private with a token, branch selection). Incremental re-indexing, cancel/retry, removal. |
| AST understanding | Functions, methods, classes, interfaces, params/returns, docstrings, imports/exports, inheritance, API endpoints (FastAPI/Flask, Express, Spring, ASP.NET, NestJS, Go `net/http`), DB models, tests, env-var names (never values), SQL tables. 12 languages are parsed structurally, plus JSON/YAML/SQL/HTML/CSS/Markdown/TOML. |
| Knowledge graph | 16 node types and 15 relationship types with source file, line, resolution confidence (`exact`/`qualified`/`heuristic`) and extraction method. Unresolved calls are recorded and never turned into fake edges. Frontend `fetch()` calls are linked to backend routes. |
| Hybrid GraphRAG | Query classification → vector (Qdrant) ∥ BM25 → graph traversal seeded by named symbols and top hits → Reciprocal Rank Fusion → cross-encoder rerank (fused, not overriding) → context with numbered sources **and graph facts**. |
| AI chat | Streaming, sessions, regenerate/clear/copy, clickable citations that open the code viewer at the cited lines, retrieval transparency, per-message provider override. |
| Citation validation | Flags unknown markers, non-existent paths and symbols, and **misused citations** (a sentence that claims something its cited source/fact doesn't support), plus counts of "Inferred:"/"Speculative:" statements. |
| Graph explorer | Cytoscape views (overview, files, calls, classes, modules, API, custom filters), lazy expand/collapse, up/downstream chains, path highlighting, search, legend, minimap, PNG/SVG export. |
| Impact analysis | Reverse-dependency traversal → direct and indirect dependents, affected files, APIs and tests, dependency paths, explainable risk score. |
| Execution flow | Forward trace from an endpoint or function through calls, DB reads/writes and external calls; uncertain steps are marked. |
| Bug investigation | Parses Python/JS/Java/C#/Go/Rust stack traces, maps frames to symbols, gathers callers/callees/tests, and has the LLM produce a cited root-cause analysis. Never edits files. |
| Documentation | Deterministic reference docs (modules, API table, data model, dependencies, setup, env vars) + optional cited LLM narratives, Markdown export. |
| Analytics | PageRank centrality, coupling (fan-in × fan-out), cycles, dependency depth, isolated files, betweenness bottlenecks, static test reach, architecture-health score. |
| RAG evaluation lab | Recall@K, Precision@K, MRR, NDCG@K, latency and graph depth for vector / keyword / graph / hybrid. Optional answer metrics (citation accuracy, LLM-judged faithfulness/relevance, unsupported-claim rate) and graph-extraction precision/recall against a hand-verified dataset. Only real runs are shown. |

## Quick start

Requirements: Python 3.12+, Node 20+, git, and [Ollama](https://ollama.com) for the default local LLM.
Docker is optional.

```bash
# 1) local model
ollama pull qwen2.5:3b          # or any chat model; choose it later in Settings → AI Models

# 2) backend
cd backend
python -m venv .venv
.venv\Scripts\activate          # Windows   (source .venv/bin/activate on macOS/Linux)
pip install -r requirements.txt
uvicorn app.main:app --port 8000

# 3) frontend (new terminal)
cd frontend
npm install
npm run dev                     # http://localhost:5173  (proxies /api → :8000)
```

On Windows you can also run `.\start.ps1` (optional `-ApiPort 8765 -WebPort 5180`). If you change the
API port, start Vite with `CODESENSE_API_URL=http://127.0.0.1:<port>`.

Open the app, go to **Repositories → Import → Demo** to index the bundled `samples/demo_shop`, then try
the chat, graph, impact and evaluation pages. The first indexing run downloads the embedding model
(~130 MB) and the first reranked query downloads the reranker (~1.1 GB) from Hugging Face. Both are cached
and run locally afterwards.

## Using your own API key (Gemini, OpenAI-compatible, Anthropic)

1. **Settings → AI Models**, open the provider card (e.g. *Google Gemini*).
2. Paste the key, then click **Test key & load models**. This only calls the provider's model-list
   endpoint; no code is sent. Pick a model from the list.
3. Tick the consent box: *"the question plus retrieved code excerpts and graph facts are sent to …"*.
4. **Save**, then either **Use for chat** or choose it as the **Analysis provider** (impact, flow, bug
   and documentation narratives). You can also pick a provider per message in the chat input bar.

Guarantees:
- Keys are encrypted with Fernet (key file `data/application/secret.key`). They are never returned to
  the browser, only masked (`AIza••••••••abcd`), and are never logged.
- The backend refuses to use a cloud provider without saved consent (HTTP 403) and refuses to make it
  the default without consent.
- Secret files (`.env*`, keys, credentials, tfstate…) are never indexed, and credential-looking values
  are redacted from chunks before they are embedded or sent to any model.
- Embeddings and reranking always run locally, whichever chat provider you use.
- Remove a key with the trash icon. Consent is revoked with it.

## Architecture

```
frontend/  React 19 · TypeScript · Vite · Tailwind 4 · shadcn-style Radix components · Zustand ·
           TanStack Query · React Router · Cytoscape.js (+dagre) · Monaco (bundled, no CDN)
backend/app/
  ingestion/   scanner (gitignore, excludes, binary/size limits, secret detection), importers (local/zip/git)
  parsers/     python_parser (ast), treesitter_parser (11 languages), data_parsers
  graph/       model (stable ids), builder (resolution), store (embedded | neo4j), analytics (networkx)
  retrieval/   chunker (AST-aware), embeddings, vector_store (Qdrant), bm25, classifier, hybrid
  rag/         context assembly, prompts, citation validation, SSE streaming
  llm/         providers: ollama, gemini, openai-compatible, anthropic
  analysis/    impact, flow, bug, docs, evaluation (+ datasets/)
  workers/     background indexer (thread pool, persisted jobs, cancel, retry, crash recovery)
  api/         REST + SSE routes (OpenAPI at /docs)
data/          application (SQLite, secret key) · repositories (clones/uploads) · embeddings (Qdrant)
```

**Storage layers.** SQLite holds metadata, symbols, chunks and a mirror of the graph. Qdrant holds one
collection per repository (`codesense_<repo_id>`). The graph store is either the embedded SQLite+NetworkX
backend (default, no server) or Neo4j (`CODESENSE_GRAPH_BACKEND=neo4j`). Neo4j is synced from the SQLite
mirror, and `POST /api/repositories/{id}/graph/resync` reconciles it after a crash or backend switch.
All ids are derived from the repository id, so repositories never share nodes, vectors or sessions.

**Incremental indexing.** Each run hashes files and diffs them against the last index. Only
added/modified files are re-parsed and re-embedded. Deleted and modified files have their chunks,
vectors and symbols removed. Call and import resolution re-runs over the whole repository from
persisted extractions, so unchanged callers of changed code are re-linked without re-parsing. The
importers of changed files are reported as invalidated dependents. Changing the embedding model triggers
a full re-embed.

## Optional services (Docker)

```bash
docker compose up -d neo4j qdrant
# .env
CODESENSE_GRAPH_BACKEND=neo4j
CODESENSE_QDRANT_URL=http://localhost:6333
```
`docker compose --profile ollama up -d` runs Ollama in a container, and `--profile app` runs the
backend container too. If Neo4j is configured but unreachable, the backend falls back to the embedded
store and `/api/health` reports `graph: degraded`.

## Tests

```bash
cd backend && .venv\Scripts\python -m pytest            # 84 tests: security, parsers, graph, incremental
                                                       # indexing, isolation, retrieval, citations, analysis,
                                                       # eval, LLM providers (mock transport), chat, settings
cd frontend && npm test                                 # vitest unit tests
cd frontend && npx playwright install chromium
CODESENSE_E2E_URL=http://localhost:5173 npm run test:e2e   # needs the stack running
```

## Configuration

See [.env.example](.env.example). Highlights: `CODESENSE_DATA_DIR`, `CODESENSE_GRAPH_BACKEND`,
`CODESENSE_QDRANT_URL`, `CODESENSE_OLLAMA_URL`, `CODESENSE_CHAT_MODEL`, `CODESENSE_EMBEDDING_MODEL`,
`CODESENSE_ALLOWED_LOCAL_ROOTS` (restricts local imports and the folder browser),
`CODESENSE_MAX_FILE_SIZE_KB`, `CODESENSE_MAX_ZIP_SIZE_MB`. Runtime settings (models, providers, indexing,
retrieval) are edited in the UI and stored in SQLite.

## Troubleshooting

| Symptom | Fix |
|---|---|
| Health dot for `llm` is red | `ollama serve` isn't running, or the model isn't pulled (`ollama list`). Check Settings → AI Models → Test. |
| Chat is slow | CPU inference of a 3–4B model takes 30–90 s per answer. Use a smaller model, a GPU, or a cloud provider with your key. |
| Hybrid search is slow | The cross-encoder runs on CPU (~3–5 s/query). Disable *Rerank* in Settings → AI Models. |
| "Embeddings skipped" warning after indexing | The embedding model couldn't be downloaded (offline). Keyword + graph search still work. Re-index once online. |
| `Port … already in use` | Start on other ports (`start.ps1 -ApiPort 8765 -WebPort 5180`). |
| Private GitHub repo fails | Provide a personal access token with `repo` read scope. The error says if authentication failed. |
| Neo4j selected but `graph: degraded` | Neo4j is unreachable. Check `docker compose ps` and `CODESENSE_NEO4J_*`. |
| Qdrant "already accessed by another instance" | Embedded Qdrant allows one process per data dir. Don't run two backends on the same `data/`, or use a Qdrant server. |

## Limitations

- Static analysis can't see dynamic dispatch, reflection, DI containers, decorators that rewrite
  functions, or names built at runtime. Such calls stay unresolved or `heuristic`.
- Type inference is lightweight (Python annotations / constructor assignments). Other languages resolve
  through imports, enclosing classes and unique names.
- DB reads/writes and external calls are detected from common patterns (ORMs, SQL literals, HTTP
  clients), not by executing code.
- The Neo4j backend's Cypher paths follow the same interface but were not run against a live Neo4j in
  this environment. The embedded backend is the tested default.
- General-purpose rerankers are weakly calibrated on source code. CodeSense fuses their ranking rather
  than trusting it outright.
- LLM-judged metrics in the evaluation lab are only as reliable as the judge model.

See [PROJECT_PLAN.md](PROJECT_PLAN.md) for design decisions and [TASKS.md](TASKS.md) for status.

License: MIT.
