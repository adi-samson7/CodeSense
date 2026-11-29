import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "@/services/api";
import type { ChatSession, IndexJob, ModelSettings, Repository, SubGraph, SymbolItem } from "@/types";

const R = (id: string) => `/api/repositories/${id}`;

export function useRepositories() {
  return useQuery({
    queryKey: ["repos"],
    queryFn: () => api.get<{ items: Repository[] }>("/api/repositories").then((r) => r.items),
    refetchInterval: (q) => (q.state.data?.some((r) => r.status === "indexing" || r.status === "pending") ? 2000 : false),
  });
}

export function useRepository(id: string | undefined) {
  return useQuery({
    queryKey: ["repo", id],
    queryFn: () => api.get<Repository>(R(id!)),
    enabled: !!id,
    refetchInterval: (q) => (q.state.data?.status === "indexing" ? 2000 : false),
  });
}

export function useIndexStatus(id: string | undefined) {
  return useQuery({
    queryKey: ["index-status", id],
    queryFn: () => api.get<{ repository_status: string; job: IndexJob | null }>(`${R(id!)}/index/status`),
    enabled: !!id,
    refetchInterval: (q) => {
      const s = q.state.data?.job?.status;
      return s === "running" || s === "queued" ? 1000 : false;
    },
  });
}

export function useIndexJobs(id: string | undefined) {
  return useQuery({ queryKey: ["index-jobs", id], queryFn: () => api.get<{ items: IndexJob[] }>(`${R(id!)}/index/jobs`).then((r) => r.items), enabled: !!id });
}

export function useStartIndex(id: string) {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (full: boolean) => api.post<IndexJob>(`${R(id)}/index`, { full }),
    onSuccess: () => {
      qc.invalidateQueries({ queryKey: ["index-status", id] });
      qc.invalidateQueries({ queryKey: ["repo", id] });
      qc.invalidateQueries({ queryKey: ["repos"] });
    },
  });
}

export function useDashboard() {
  return useQuery({ queryKey: ["dashboard"], queryFn: () => api.get<any>("/api/dashboard"), refetchInterval: 10_000 });
}

export function useHealth() {
  return useQuery({ queryKey: ["health"], queryFn: () => api.get<any>("/api/health"), refetchInterval: 30_000, retry: false });
}

export function useOverview(id: string | undefined) {
  return useQuery({ queryKey: ["overview", id], queryFn: () => api.get<any>(`${R(id!)}/overview`), enabled: !!id });
}

export function useFiles(id: string | undefined) {
  return useQuery({
    queryKey: ["files", id],
    queryFn: () => api.get<{ items: { path: string; language: string | null; lines: number; size: number; status: string; error: string | null; symbols: number }[] }>(`${R(id!)}/files`).then((r) => r.items),
    enabled: !!id,
  });
}

export function useFileContent(id: string | undefined, path: string | null) {
  return useQuery({
    queryKey: ["file", id, path],
    queryFn: () => api.get<{ path: string; language: string | null; content: string; redactions: number; stale: boolean; parse_errors: string | null; symbols: SymbolItem[] }>(`${R(id!)}/files/content`, { path: path! }),
    enabled: !!id && !!path,
  });
}

export function useSymbols(id: string | undefined, q: string, kinds?: string[], pageSize = 30) {
  return useQuery({
    queryKey: ["symbols", id, q, kinds],
    queryFn: () => api.get<{ total: number; items: SymbolItem[] }>(`${R(id!)}/symbols`, { q, kind: kinds, page_size: pageSize }),
    enabled: !!id,
  });
}

export function useGraphSearch(id: string | undefined, q: string, kinds?: string[]) {
  return useQuery({
    queryKey: ["graph-search", id, q, kinds],
    queryFn: () => api.get<{ items: any[] }>(`${R(id!)}/graph/search`, { q, kinds }).then((r) => r.items),
    enabled: !!id && q.trim().length > 0,
  });
}

export function useGraph(id: string | undefined, view: string, opts: { node_kinds?: string[]; edge_types?: string[]; limit?: number }) {
  return useQuery({
    queryKey: ["graph", id, view, opts],
    queryFn: () => api.get<SubGraph & { counts: any }>(`${R(id!)}/graph`, { view, ...opts }),
    enabled: !!id,
    // A refetch replaces the graph and re-runs the layout, which makes the view jump; only reload on explicit changes.
    refetchOnWindowFocus: false,
    refetchOnReconnect: false,
    staleTime: 60_000,
  });
}

export function useAnalytics(id: string | undefined) {
  return useQuery({ queryKey: ["analytics", id], queryFn: () => api.get<any>(`${R(id!)}/graph/analytics`), enabled: !!id });
}

export function useArchitectureHealth(id: string | undefined) {
  return useQuery({ queryKey: ["arch-health", id], queryFn: () => api.get<any>(`${R(id!)}/architecture-health`), enabled: !!id });
}

export function useSessions(id: string | undefined) {
  return useQuery({ queryKey: ["sessions", id], queryFn: () => api.get<{ items: ChatSession[] }>(`${R(id!)}/chat/sessions`).then((r) => r.items), enabled: !!id });
}

export function useReports(id: string | undefined, kind: string) {
  return useQuery({ queryKey: ["reports", id, kind], queryFn: () => api.get<{ items: any[] }>(`${R(id!)}/reports`, { kind }).then((r) => r.items), enabled: !!id });
}

export function useModelSettings() {
  return useQuery({ queryKey: ["settings", "models"], queryFn: () => api.get<ModelSettings>("/api/settings/models") });
}

export function useSaveModelSettings() {
  const qc = useQueryClient();
  return useMutation({
    mutationFn: (patch: Record<string, unknown>) => api.put<ModelSettings>("/api/settings/models", patch),
    onSuccess: (data) => {
      qc.setQueryData(["settings", "models"], data);
      qc.invalidateQueries({ queryKey: ["health"] });
    },
  });
}
