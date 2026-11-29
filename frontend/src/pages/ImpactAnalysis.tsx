import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertTriangle, FileCode2, FlaskConical, Globe, Route, Zap } from "lucide-react";
import { useEffect } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { NarrativePanel } from "@/components/analysis/NarrativePanel";
import { ReportHistory } from "@/components/analysis/ReportHistory";
import { CodeGraph } from "@/components/graph/CodeGraph";
import { KIND_STYLE } from "@/components/graph/graphStyle";
import { SymbolPicker } from "@/components/repository/SymbolPicker";
import { Select } from "@/components/ui/overlays";
import { Badge, Card, CardContent, CardHeader, CardTitle, EmptyState, ErrorNote, PageHeader, Spinner } from "@/components/ui/primitives";
import { useRepo } from "@/hooks/useRepo";
import { cn } from "@/lib/utils";
import { api } from "@/services/api";
import { useState } from "react";

const RISK_TONE: Record<string, string> = { low: "text-success border-success/30 bg-success/10", medium: "text-warning border-warning/30 bg-warning/10", high: "text-orange-400 border-orange-400/30 bg-orange-400/10", critical: "text-danger border-danger/30 bg-danger/10" };

function SymbolRow({ repoId, s, extra }: { repoId: string; s: any; extra?: React.ReactNode }) {
  return (
    <Link to={`/repos/${repoId}/files?path=${encodeURIComponent(s.file_path ?? "")}&line=${s.line ?? s.start_line ?? 1}`}
      className="flex items-center gap-2 rounded px-2 py-1 hover:bg-panel-2">
      <span className="h-2 w-2 shrink-0 rounded-sm" style={{ background: KIND_STYLE[s.kind]?.color }} />
      <span className="truncate font-mono text-[12px]">{s.qualified_name ?? s.name}</span>
      {extra}
      <span className="ml-auto max-w-[45%] shrink-0 truncate text-[11px] text-muted">{s.file_path}{(s.line ?? s.start_line) ? `:${s.line ?? s.start_line}` : ""}</span>
    </Link>
  );
}

export default function ImpactAnalysis() {
  const repo = useRepo();
  const qc = useQueryClient();
  const [params, setParams] = useSearchParams();
  const [depth, setDepth] = useState("4");
  const reportId = params.get("report");

  const run = useMutation({
    mutationFn: (nodeId: string) => api.post<any>(`/api/repositories/${repo.id}/impact-analysis`, { node_id: nodeId, max_depth: Number(depth) }),
    onSuccess: (r) => {
      setParams({ report: r.report_id });
      qc.setQueryData(["report", repo.id, r.report_id], { id: r.report_id, result: r });
      qc.invalidateQueries({ queryKey: ["reports", repo.id, "impact"] });
    },
  });
  const { data: saved, isFetching } = useQuery({
    queryKey: ["report", repo.id, reportId],
    queryFn: () => api.get<any>(`/api/repositories/${repo.id}/reports/${reportId}`),
    enabled: !!reportId,
  });
  const rep = saved?.result;

  // deep links: ?node=<id> or ?file=<path>
  useEffect(() => {
    const node = params.get("node");
    const file = params.get("file");
    if (node) run.mutate(node);
    else if (file) {
      api.get<{ items: any[] }>(`/api/repositories/${repo.id}/graph/search`, { q: file.split("/").pop()!, kinds: ["File"] }).then((r) => {
        const hit = r.items.find((n) => n.file_path === file);
        if (hit) run.mutate(hit.id);
      });
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  return (
    <div className="mx-auto max-w-7xl p-6">
      <PageHeader icon={Zap} title="Change impact analysis" description="Select a file, function, class or method to see what could be affected by changing it."
        actions={<ReportHistory repoId={repo.id} kind="impact" onOpen={(id) => setParams({ report: id })} />} />
      <div className="mb-5 flex gap-2">
        <SymbolPicker repoId={repo.id} onPick={(n) => run.mutate(n.id)} className="flex-1" autoFocus kinds={["Function", "Method", "Class", "Interface", "DatabaseModel", "File", "ApiEndpoint", "Variable"]} />
        <Select value={depth} onValueChange={setDepth} className="w-40" options={[2, 3, 4, 6, 8].map((d) => ({ value: String(d), label: `Depth ${d} hops` }))} />
      </div>
      <ErrorNote error={run.error} className="mb-4" />
      {(run.isPending || isFetching) && <Spinner />}
      {!rep && !run.isPending && !isFetching && <EmptyState icon={Zap} title="No analysis yet" description="Pick a symbol above. CodeSense traverses reverse dependencies in the knowledge graph and scores risk from explainable signals." />}
      {rep && !run.isPending && (
        <div className="space-y-4">
          <div className="grid gap-4 lg:grid-cols-3">
            <Card className="lg:col-span-2">
              <CardHeader>
                <div>
                  <CardTitle className="font-mono">{rep.target.qualified_name}</CardTitle>
                  <p className="mt-0.5 text-xs text-muted">{rep.target.kind} · {rep.target.file_path}{rep.target.start_line ? `:${rep.target.start_line}` : ""}{rep.included_symbols.length ? ` · includes ${rep.included_symbols.length} member symbols` : ""}</p>
                </div>
                <span className={cn("rounded-md border px-2.5 py-1 text-sm font-semibold uppercase tracking-wide", RISK_TONE[rep.risk.level])}>{rep.risk.level} risk</span>
              </CardHeader>
              <CardContent>
                <table className="w-full text-xs">
                  <thead><tr className="text-left text-muted"><th className="py-1 font-medium">Signal</th><th className="font-medium">Value</th><th className="text-right font-medium">Points</th></tr></thead>
                  <tbody>
                    {rep.risk.signals.map((s: any) => (
                      <tr key={s.name} className="border-t border-border">
                        <td className="py-1.5"><div>{s.name}</div><div className="text-[11px] text-muted">{s.explanation}</div></td>
                        <td className="tabular-nums">{s.value}</td>
                        <td className="text-right tabular-nums">{s.points}</td>
                      </tr>
                    ))}
                    <tr className="border-t border-border font-medium"><td className="py-1.5">Score</td><td /><td className="text-right tabular-nums">{rep.risk.score}</td></tr>
                  </tbody>
                </table>
                <p className="mt-2 flex items-start gap-1.5 text-[11px] text-muted"><AlertTriangle className="mt-px h-3 w-3 shrink-0 text-warning" />{rep.risk.note}{rep.risk.heuristic_share > 0 && ` ${Math.round(rep.risk.heuristic_share * 100)}% of dependents are inferred.`}</p>
              </CardContent>
            </Card>
            <Card>
              <CardHeader><CardTitle>Summary</CardTitle></CardHeader>
              <CardContent className="space-y-1.5 text-[13px]">
                {[["Direct dependents", rep.direct_dependents.length], ["Indirect dependents", rep.indirect_dependents.length], ["Affected files", rep.affected_files.length],
                  ["Affected API endpoints", rep.affected_apis.length], ["Related tests", rep.related_tests.length]].map(([k, v]) => (
                  <div key={k as string} className="flex justify-between"><span className="text-muted">{k}</span><span className="tabular-nums">{v}</span></div>
                ))}
                {rep.truncated && <Badge variant="warning">traversal truncated</Badge>}
                <div className="border-t border-border pt-2">
                  <div className="mb-1 text-xs font-medium">Recommendations</div>
                  <ul className="list-disc space-y-1 pl-4 text-xs text-foreground/85">{rep.recommendations.map((r: string) => <li key={r}>{r}</li>)}</ul>
                </div>
              </CardContent>
            </Card>
          </div>

          <div className="grid gap-4 lg:grid-cols-2">
            <Card>
              <CardHeader><CardTitle>Direct dependents</CardTitle></CardHeader>
              <CardContent className="max-h-80 overflow-auto">
                {rep.direct_dependents.length === 0 && <p className="text-xs text-muted">Nothing references this symbol directly.</p>}
                {rep.direct_dependents.map((d: any) => (
                  <SymbolRow key={d.id} repoId={repo.id} s={d} extra={<><Badge variant="outline">{d.via}</Badge>{d.certainty === "inferred" && <Badge variant="warning">inferred</Badge>}</>} />
                ))}
              </CardContent>
            </Card>
            <Card>
              <CardHeader><CardTitle>Impact graph</CardTitle></CardHeader>
              <CardContent className="h-80 p-0">
                <CodeGraph layout="dagre" minimap={false}
                  nodes={rep.graph.nodes.map((n: any) => ({ id: n.id, kind: n.kind, name: n.name, file_path: n.file_path, props: { qualified_name: n.qualified_name } }))}
                  edges={rep.graph.edges.map((e: any, i: number) => ({ id: `e${i}`, source: e.source, target: e.target, type: e.type, resolution: e.resolution }))}
                  classes={{ [rep.target.id]: "seed" }} />
              </CardContent>
            </Card>
          </div>

          <div className="grid gap-4 lg:grid-cols-3">
            <Card>
              <CardHeader><CardTitle className="flex items-center gap-1.5"><Globe className="h-3.5 w-3.5" /> Affected APIs</CardTitle></CardHeader>
              <CardContent>
                {rep.affected_apis.length === 0 && <p className="text-xs text-muted">No HTTP endpoints reachable.</p>}
                {rep.affected_apis.map((a: any) => <SymbolRow key={a.id} repoId={repo.id} s={a} extra={<Badge variant="outline">{a.distance} hop</Badge>} />)}
              </CardContent>
            </Card>
            <Card>
              <CardHeader><CardTitle className="flex items-center gap-1.5"><FlaskConical className="h-3.5 w-3.5" /> Related tests</CardTitle></CardHeader>
              <CardContent>
                {rep.related_tests.length === 0 && <p className="text-xs text-warning">No tests reach this code statically.</p>}
                {rep.related_tests.map((t: any) => <SymbolRow key={t.id} repoId={repo.id} s={t} extra={t.direct && <Badge variant="success">direct</Badge>} />)}
              </CardContent>
            </Card>
            <Card>
              <CardHeader><CardTitle className="flex items-center gap-1.5"><FileCode2 className="h-3.5 w-3.5" /> Affected files</CardTitle></CardHeader>
              <CardContent className="max-h-64 overflow-auto">
                {rep.affected_files.map((f: string) => (
                  <Link key={f} to={`/repos/${repo.id}/files?path=${encodeURIComponent(f)}`} className="block truncate rounded px-2 py-0.5 font-mono text-[12px] hover:bg-panel-2">{f}</Link>
                ))}
              </CardContent>
            </Card>
          </div>

          {rep.indirect_dependents.length > 0 && (
            <Card>
              <CardHeader><CardTitle>Indirect dependents</CardTitle></CardHeader>
              <CardContent className="grid max-h-72 gap-x-4 overflow-auto md:grid-cols-2">
                {rep.indirect_dependents.map((d: any) => <SymbolRow key={d.id} repoId={repo.id} s={d} extra={<><Badge variant="outline">{d.distance} hops</Badge>{d.certainty === "inferred" && <Badge variant="warning">inferred</Badge>}</>} />)}
              </CardContent>
            </Card>
          )}

          {rep.dependency_paths.length > 0 && (
            <Card>
              <CardHeader><CardTitle className="flex items-center gap-1.5"><Route className="h-3.5 w-3.5" /> Dependency paths (longest first)</CardTitle></CardHeader>
              <CardContent className="space-y-1.5">
                {rep.dependency_paths.map((p: any, i: number) => (
                  <div key={i} className="flex flex-wrap items-center gap-1 font-mono text-[11.5px]">
                    {p.steps.map((s: any, j: number) => (
                      <span key={j} className="inline-flex items-center gap-1">
                        {j === 0 && <span>{s.from}</span>}
                        <span className={cn("rounded px-1 text-[10px]", s.resolution === "heuristic" ? "bg-warning/15 text-warning" : "bg-panel-2 text-muted")}>—{s.type}→</span>
                        <span>{s.to}</span>
                      </span>
                    ))}
                  </div>
                ))}
              </CardContent>
            </Card>
          )}

          <NarrativePanel repoId={repo.id} path={`/api/repositories/${repo.id}/reports/${reportId}/explain`} saved={rep.narrative} title="AI impact summary" buttonLabel="Summarise impact" />
        </div>
      )}
    </div>
  );
}
