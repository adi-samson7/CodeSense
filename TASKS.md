# CodeSense — Tasks

Legend: `[x]` done and tested · `[~]` implemented, partially verified (see note) · `[ ]` not started

## Phase 1 — Foundation
- [x] Backend skeleton (FastAPI, settings, logging, error envelope)
- [x] SQLite models + session management
- [x] Health checks: SQLite, graph store, Qdrant, LLM provider, embedding model
- [x] Settings API (models, providers, indexing, retrieval, storage) with encrypted API keys
- [x] LLM providers: Ollama, Gemini, OpenAI-compatible, Anthropic (streaming, model listing, error mapping)
- [x] Custom API key flow: test unsaved key, masked display, consent gate, per-purpose routing (chat vs analysis), per-message override
- [x] Frontend shell: collapsible sidebar, repo switcher, health indicator, router, query client
- [x] Dashboard

## Phase 2 — Ingestion
- [x] Local folder import (server-side path + folder browser, allowed-roots restriction)
- [x] ZIP upload with safe extraction (traversal, symlinks, bombs, entry/size limits)
- [~] GitHub import (public + token, branch listing/selection, re-fetch). URL validation and env-scoped token handling are unit tested; no live clone was run in the test suite
- [x] Scanner: language detection, nested .gitignore, default excludes, size limits, binary detection
- [x] Secret exclusion (files) + credential redaction (chunk text)
- [x] Hash-based change detection (added/modified/deleted/renamed)
- [x] Background jobs: progress (SSE + polling), cancellation, automatic + manual retry, crash recovery

## Phase 3 — AST + Graph
- [x] Python extractor (ast) incl. endpoints, DB models, tests, env vars, DB access, lightweight typing
- [x] Tree-sitter extractor (JS/TS/TSX/Java/C/C++/C#/Go/Rust/PHP/Ruby)
- [x] Config/markup extractors (JSON/YAML/SQL/HTML/CSS/Markdown/TOML)
- [x] Import + call resolution with confidence; unresolved calls kept, not fabricated
- [x] Embedded graph store with diff sync; [~] Neo4j store (same interface, not run against a live Neo4j here)
- [x] Analytics: PageRank, betweenness, coupling, cycles, depth, isolated files, test reach

## Phase 4 — RAG
- [x] AST-aware chunking (symbol chunks, class summaries, module remainder, split with overlap)
- [x] Local embeddings (bge-small) + per-repo Qdrant collections
- [x] BM25 with identifier splitting and prefix stems
- [x] Graph retrieval (named-symbol / stem / anchor seeds, multi-hop, graph facts)
- [x] Rule-based query classification + strategy selection; deterministic follow-up rewriting
- [x] RRF fusion + cross-encoder rerank (fused as an extra ranking)
- [x] Context assembly + citation validation (markers, paths, symbols, claim–citation consistency)

## Phase 5 — Chat
- [x] Streaming chat (SSE), sessions, history, regenerate, clear, copy
- [x] Clickable citations → code viewer at cited line range; suspect citations highlighted
- [x] Verified with the real local model (qwen2.5:3b via Ollama)

## Phase 6 — Graph explorer
- [x] Views, lazy expand/collapse, filters, search, path highlight, chains, legend, minimap, PNG/SVG export

## Phase 7 — Intelligence
- [x] Change impact analysis + explainable risk + LLM summary
- [x] Execution flow explorer + LLM explanation
- [x] Bug investigation (stack trace parsing, frame mapping) + LLM root-cause analysis
- [x] Documentation generator + LLM narratives + Markdown export
- [x] Architecture health

## Phase 8 — Evaluation & polish
- [x] Eval lab: built-in dataset (demo_shop), custom questions, retrieval metrics, mode comparison, graph metrics
- [~] Answer metrics (LLM judge): implemented. Only exercised via a mock transport in tests; a full LLM-judged run on CPU takes a long time
- [x] Backend tests (84, pytest), frontend unit tests (vitest), e2e (Playwright, 8 flows)
- [x] Docker Compose (Neo4j, Qdrant, optional Ollama/backend), README, troubleshooting, .env.example

## Backlog / future
- [ ] Repository comparison (branches/versions), git history intelligence
- [ ] VS Code extension
- [ ] Stronger type inference for TS/Java (declared variable types)
- [ ] Code-tuned reranker option
