export type RepoStatus = "pending" | "indexing" | "ready" | "failed" | "cancelled";

export interface Repository {
  id: string;
  name: string;
  source_type: "local" | "zip" | "github";
  source: string;
  path: string;
  branch: string | null;
  branches: string[];
  status: RepoStatus;
  error: string | null;
  languages: Record<string, { files: number; lines: number }>;
  file_count: number;
  function_count: number;
  class_count: number;
  module_count: number;
  stats: Record<string, any>;
  index_version: number;
  exclude_patterns: string[];
  has_token: boolean;
  last_indexed_at: string | null;
  created_at: string | null;
}

export interface IndexJob {
  id: string;
  repo_id: string;
  status: "queued" | "running" | "completed" | "completed_with_warnings" | "failed" | "cancelled";
  phase: string;
  progress: number;
  message: string | null;
  stats: Record<string, any>;
  error: string | null;
  attempt: number;
  full: boolean;
  created_at: string | null;
  started_at: string | null;
  finished_at: string | null;
}

export interface GraphNode {
  id: string;
  kind: string;
  name: string;
  file_path: string | null;
  props: Record<string, any>;
}

export interface GraphEdge {
  id: string;
  source: string;
  target: string;
  type: string;
  file_path?: string | null;
  line?: number | null;
  confidence?: number;
  resolution?: string;
  method?: string;
  props?: Record<string, any>;
}

export interface SubGraph {
  nodes: GraphNode[];
  edges: GraphEdge[];
  truncated?: boolean;
  total_matching_nodes?: number;
}

export interface Citation {
  marker: string;
  kind: "source" | "graph_fact";
  file_path?: string;
  start_line?: number;
  end_line?: number;
  symbol?: string | null;
  symbol_type?: string;
  excerpt?: string;
  source?: string;
  target?: string;
  type?: string;
  line?: number | null;
  resolution?: string;
}

export interface Validation {
  valid_markers: string[];
  invalid_markers: string[];
  citation_coverage: number | null;
  unknown_paths: string[];
  unverified_symbols: string[];
  declared_insufficient: boolean;
  sources_available: number;
  facts_available: number;
  inferred_statements: number;
  speculative_statements: number;
  mismatched_citations?: { marker: string; sentence: string; reason: string }[];
  suspect_markers?: string[];
  status: "ok" | "warnings";
}

export interface ChatMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  citations: Citation[];
  meta: Record<string, any>;
  created_at: string;
}

export interface ChatSession {
  id: string;
  repo_id: string;
  title: string;
  created_at: string;
  updated_at: string;
}

export interface SymbolItem {
  id: string;
  name: string;
  qualified_name: string;
  kind: string;
  file_path: string;
  start_line: number;
  end_line: number;
  signature: string | null;
  docstring?: string | null;
  language?: string | null;
}

export interface ProviderConfig {
  model: string;
  base_url?: string;
  num_ctx?: number;
  has_api_key?: boolean;
  api_key_masked?: string | null;
  label: string;
  is_cloud: boolean;
}

export interface AISettings {
  active_provider: string;
  analysis_provider: string | null;
  temperature: number;
  max_output_tokens: number;
  providers: Record<string, ProviderConfig>;
  cloud_consent: Record<string, boolean>;
}

export interface ModelSettings {
  ai: AISettings;
  models: { embedding_model: string; reranker_model: string; reranker_enabled: boolean };
  embedding_loaded: boolean;
  reranker_loaded: boolean;
}
