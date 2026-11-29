import { Activity } from "lucide-react";
import { Link } from "react-router-dom";
import { Badge, Card, CardContent, CardHeader, CardTitle, PageHeader, Progress, Skeleton, Stat } from "@/components/ui/primitives";
import { useAnalytics, useFiles } from "@/hooks/queries";
import { useRepo } from "@/hooks/useRepo";
import { formatNumber } from "@/lib/utils";

export default function CodeMetrics() {
  const repo = useRepo();
  const { data: files } = useFiles(repo.id);
  const { data: a } = useAnalytics(repo.id);
  if (!files || !a) return <div className="p-6"><Skeleton className="h-96" /></div>;
  const nodes = repo.stats.nodes ?? {};
  const edges = repo.stats.edges ?? {};
  const largest = [...files].sort((x, y) => y.lines - x.lines).slice(0, 12);
  const densest = [...files].sort((x, y) => y.symbols - x.symbols).slice(0, 12);
  const maxLines = largest[0]?.lines || 1;
  const errors = files.filter((f) => f.status === "error");
  const skipped = repo.stats.skipped ?? {};
  const edgeEntries = Object.entries(edges as Record<string, number>).sort((x, y) => y[1] - x[1]);
  const maxEdge = edgeEntries[0]?.[1] || 1;

  return (
    <div className="mx-auto max-w-7xl p-6">
      <PageHeader icon={Activity} title="Code metrics" description="Counts and distributions extracted by static analysis." />
      <div className="grid grid-cols-2 gap-3 md:grid-cols-6">
        <Stat label="Lines" value={formatNumber(repo.stats.lines)} />
        <Stat label="Files" value={formatNumber(repo.file_count)} />
        <Stat label="Chunks" value={formatNumber(repo.stats.chunks)} hint={`${formatNumber(repo.stats.vectors_indexed)} embedded last run`} />
        <Stat label="Tests" value={formatNumber(repo.stats.tests)} />
        <Stat label="Call edges" value={formatNumber(edges.CALLS)} />
        <Stat label="Parse errors" value={formatNumber(repo.stats.parse_errors)} />
      </div>
      <div className="mt-4 grid gap-4 lg:grid-cols-3">
        <Card>
          <CardHeader><CardTitle>Graph nodes by kind</CardTitle></CardHeader>
          <CardContent className="space-y-1">{Object.entries(nodes as Record<string, number>).sort((x, y) => y[1] - x[1]).map(([k, v]) => (
            <div key={k} className="flex justify-between text-[12.5px]"><span>{k}</span><span className="tabular-nums text-muted">{v}</span></div>
          ))}</CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle>Relationships by type</CardTitle></CardHeader>
          <CardContent className="space-y-1.5">{edgeEntries.map(([k, v]) => (
            <div key={k}><div className="flex justify-between text-[12px]"><span className="font-mono">{k}</span><span className="tabular-nums text-muted">{v}</span></div><Progress value={(v / maxEdge) * 100} /></div>
          ))}</CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle>Excluded during scan</CardTitle></CardHeader>
          <CardContent className="space-y-1">
            {Object.entries(skipped as Record<string, number>).map(([k, v]) => <div key={k} className="flex justify-between text-[12.5px]"><span>{k.replace(/_/g, " ")}</span><span className="tabular-nums text-muted">{v}</span></div>)}
            <p className="pt-1 text-[11px] text-muted">Secret files (.env, keys, credentials) are never read into embeddings or LLM context.</p>
          </CardContent>
        </Card>
      </div>
      <div className="mt-4 grid gap-4 lg:grid-cols-2">
        <Card>
          <CardHeader><CardTitle>Largest files</CardTitle></CardHeader>
          <CardContent className="space-y-1.5">{largest.map((f) => (
            <Link key={f.path} to={`/repos/${repo.id}/files?path=${encodeURIComponent(f.path)}`} className="block hover:opacity-80">
              <div className="flex justify-between text-[12px]"><span className="truncate font-mono">{f.path}</span><span className="tabular-nums text-muted">{f.lines}</span></div>
              <Progress value={(f.lines / maxLines) * 100} />
            </Link>
          ))}</CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle>Most symbols per file</CardTitle></CardHeader>
          <CardContent>{densest.map((f) => (
            <Link key={f.path} to={`/repos/${repo.id}/files?path=${encodeURIComponent(f.path)}`} className="flex justify-between rounded px-2 py-0.5 text-[12px] hover:bg-panel-2">
              <span className="truncate font-mono">{f.path}</span><Badge variant="outline">{f.symbols}</Badge>
            </Link>
          ))}</CardContent>
        </Card>
      </div>
      {errors.length > 0 && (
        <Card className="mt-4">
          <CardHeader><CardTitle>Files with parse errors</CardTitle></CardHeader>
          <CardContent>{errors.map((f) => <div key={f.path} className="py-0.5 text-[12px]"><span className="font-mono">{f.path}</span> <span className="text-warning">{f.error}</span></div>)}</CardContent>
        </Card>
      )}
      <p className="mt-3 text-[11px] text-muted">Call graph: {a.call_graph.nodes} callables · {a.call_graph.edges} resolved calls. Unresolved calls are listed per symbol in the graph explorer.</p>
    </div>
  );
}
