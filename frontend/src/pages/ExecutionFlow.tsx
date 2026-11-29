import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, Database, Globe, Search, Waypoints } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { NarrativePanel } from "@/components/analysis/NarrativePanel";
import { ReportHistory } from "@/components/analysis/ReportHistory";
import { CodeGraph } from "@/components/graph/CodeGraph";
import { KIND_STYLE } from "@/components/graph/graphStyle";
import { SymbolPicker } from "@/components/repository/SymbolPicker";
import { Button } from "@/components/ui/button";
import { Badge, Card, CardContent, CardHeader, CardTitle, EmptyState, ErrorNote, Input, PageHeader, Spinner } from "@/components/ui/primitives";
import { useRepo } from "@/hooks/useRepo";
import { cn } from "@/lib/utils";
import { api } from "@/services/api";

const EXAMPLES = ["login", "register user", "get user", "payment", "upload", "checkout"];

export default function ExecutionFlow() {
  const repo = useRepo();
  const qc = useQueryClient();
  const [params, setParams] = useSearchParams();
  const [query, setQuery] = useState("");
  const reportId = params.get("report");

  const entries = useMutation({ mutationFn: (q: string) => api.post<{ items: any[] }>(`/api/repositories/${repo.id}/execution-flow/entry-points`, { query: q }).then((r) => r.items) });
  const trace = useMutation({
    mutationFn: (entry_id: string) => api.post<any>(`/api/repositories/${repo.id}/execution-flow`, { entry_id }),
    onSuccess: (r) => {
      setParams({ report: r.report_id });
      qc.setQueryData(["report", repo.id, r.report_id], { id: r.report_id, result: r });
      qc.invalidateQueries({ queryKey: ["reports", repo.id, "flow"] });
    },
  });
  const { data: saved } = useQuery({ queryKey: ["report", repo.id, reportId], queryFn: () => api.get<any>(`/api/repositories/${repo.id}/reports/${reportId}`), enabled: !!reportId });
  const flow = saved?.result;

  useEffect(() => {
    const e = params.get("entry");
    if (e) trace.mutate(e);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const classes: Record<string, string> = {};
  flow?.steps.forEach((s: any) => { if (s.certainty === "uncertain") classes[s.node.id] = "uncertain"; });
  if (flow) classes[flow.entry.id] = "seed";

  return (
    <div className="mx-auto max-w-7xl p-6">
      <PageHeader icon={Waypoints} title="Execution flow explorer" description="Trace how an operation travels through the code: entry point → calls → data access → external services."
        actions={<ReportHistory repoId={repo.id} kind="flow" onOpen={(id) => setParams({ report: id })} />} />
      <div className="grid gap-3 md:grid-cols-2">
        <form className="flex gap-2" onSubmit={(e) => { e.preventDefault(); if (query.trim()) entries.mutate(query); }}>
          <Input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Describe an operation, e.g. “user login”" />
          <Button type="submit" variant="secondary"><Search /> Find entry points</Button>
        </form>
        <SymbolPicker repoId={repo.id} onPick={(n) => trace.mutate(n.id)} kinds={["ApiEndpoint", "Function", "Method", "Test"]} placeholder="…or pick an exact entry point" />
      </div>
      <div className="mt-2 flex flex-wrap gap-1.5">
        {EXAMPLES.map((x) => <button key={x} onClick={() => { setQuery(x); entries.mutate(x); }} className="rounded border border-border px-2 py-0.5 text-[11px] text-muted hover:text-foreground">{x}</button>)}
      </div>
      {entries.data && (
        <Card className="mt-3">
          <CardContent className="py-2">
            {entries.data.length === 0 && <p className="text-xs text-muted">No matching entry points.</p>}
            {entries.data.map((e) => (
              <button key={e.id} onClick={() => trace.mutate(e.id)} className="flex w-full items-center gap-2 rounded px-2 py-1.5 text-left hover:bg-panel-2">
                <span className="h-2 w-2 rounded-sm" style={{ background: KIND_STYLE[e.kind]?.color }} />
                <span className="font-mono text-[12.5px]">{e.qualified_name}</span>
                <Badge variant="outline">{e.kind}</Badge>
                <span className="ml-auto truncate text-[11px] text-muted">{e.file_path}:{e.start_line}</span>
              </button>
            ))}
          </CardContent>
        </Card>
      )}
      <ErrorNote error={trace.error ?? entries.error} className="mt-3" />
      {trace.isPending && <Spinner className="mt-4" />}
      {!flow && !trace.isPending && <EmptyState className="mt-5" icon={Waypoints} title="Pick an entry point" description="API endpoints, event handlers and top-level functions work best." />}
      {flow && !trace.isPending && (
        <div className="mt-5 space-y-4">
          <div className="flex flex-wrap items-center gap-2 text-xs">
            <Badge variant="accent">{flow.stats.steps} steps</Badge>
            <Badge variant="outline">depth {flow.stats.max_depth}</Badge>
            {flow.stats.uncertain_steps > 0 && <Badge variant="warning">{flow.stats.uncertain_steps} uncertain</Badge>}
            {flow.stats.truncated && <Badge variant="warning">truncated</Badge>}
            <span className="text-muted">{flow.note}</span>
          </div>
          <div className="grid gap-4 lg:grid-cols-5">
            <Card className="lg:col-span-2">
              <CardHeader><CardTitle>Steps</CardTitle></CardHeader>
              <CardContent className="max-h-[560px] overflow-auto">
                {flow.steps.map((s: any) => (
                  <div key={s.order} className={cn("relative border-l border-border py-1.5 pl-3", s.revisit && "opacity-50")} style={{ marginLeft: s.depth * 14 }}>
                    <span className="absolute -left-[4px] top-3 h-2 w-2 rounded-full" style={{ background: KIND_STYLE[s.node.kind]?.color }} />
                    <div className="flex items-center gap-1.5">
                      <span className="text-[10.5px] tabular-nums text-muted">{s.order}.</span>
                      <Link to={`/repos/${repo.id}/files?path=${encodeURIComponent(s.node.file_path ?? "")}&line=${s.node.start_line ?? 1}&end=${s.node.end_line ?? ""}`} className="truncate font-mono text-[12px] hover:text-accent">{s.node.qualified_name}</Link>
                      {s.via && <Badge variant="outline" className="px-1 text-[9.5px]">{s.via.type}{s.via.line ? ` :${s.via.line}` : ""}</Badge>}
                      {s.certainty === "uncertain" && <Badge variant="warning" className="px-1 text-[9.5px]">uncertain</Badge>}
                      {s.revisit && <Badge variant="outline" className="px-1 text-[9.5px]">seen</Badge>}
                    </div>
                    <div className="text-[11px] text-muted">{s.node.kind} · {s.node.file_path}{s.node.start_line ? `:${s.node.start_line}` : ""}</div>
                    {s.effects.map((e: any, i: number) => (
                      <div key={i} className="mt-0.5 flex items-center gap-1 text-[11px] text-foreground/80">
                        {e.kind === "database" ? <Database className="h-3 w-3 text-pink-400" /> : <Globe className="h-3 w-3 text-cyan-400" />} {e.detail}
                      </div>
                    ))}
                    {s.unresolved_calls && <div className="mt-0.5 flex items-center gap-1 text-[10.5px] text-warning"><AlertTriangle className="h-3 w-3" /> unresolved: {s.unresolved_calls.join(", ")}</div>}
                  </div>
                ))}
              </CardContent>
            </Card>
            <Card className="lg:col-span-3">
              <CardHeader><CardTitle>Flow graph</CardTitle><span className="text-[11px] text-muted">dashed amber border = uncertain step</span></CardHeader>
              <CardContent className="h-[560px] p-0">
                <CodeGraph layout="dagre" edgeLabels classes={classes}
                  nodes={flow.graph.nodes.map((n: any) => ({ id: n.id, kind: n.kind, name: n.name, file_path: n.file_path, props: { qualified_name: n.qualified_name, start_line: n.start_line } }))}
                  edges={flow.graph.edges.map((e: any, i: number) => ({ id: `f${i}`, source: e.source, target: e.target, type: e.type, resolution: e.resolution }))} />
              </CardContent>
            </Card>
          </div>
          {flow.alternatives?.length > 0 && (
            <div className="text-xs text-muted">Other candidate entry points: {flow.alternatives.map((a: any) => (
              <button key={a.id} onClick={() => trace.mutate(a.id)} className="mr-2 font-mono text-foreground/80 hover:text-accent">{a.qualified_name}</button>
            ))}</div>
          )}
          <NarrativePanel repoId={repo.id} path={`/api/repositories/${repo.id}/reports/${reportId}/explain`} saved={flow.narrative} title="Step-by-step explanation" buttonLabel="Explain this flow" />
        </div>
      )}
    </div>
  );
}
