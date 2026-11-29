import { ShieldCheck } from "lucide-react";
import { Link } from "react-router-dom";
import { Badge, Card, CardContent, CardHeader, CardTitle, PageHeader, Progress, Skeleton } from "@/components/ui/primitives";
import { useArchitectureHealth } from "@/hooks/queries";
import { useRepo } from "@/hooks/useRepo";
import { cn, pct } from "@/lib/utils";

const SEV: Record<string, "danger" | "warning" | "default" | "outline"> = { high: "danger", medium: "warning", low: "default", info: "outline" };

export default function ArchitectureHealth() {
  const repo = useRepo();
  const { data: h, isLoading } = useArchitectureHealth(repo.id);
  if (isLoading || !h) return <div className="p-6"><Skeleton className="h-96" /></div>;
  const tone = h.score >= 80 ? "text-success" : h.score >= 60 ? "text-warning" : "text-danger";
  const cov = h.coverage;
  return (
    <div className="mx-auto max-w-6xl p-6">
      <PageHeader icon={ShieldCheck} title="Architecture health" description={h.score_note} />
      <div className="grid gap-4 md:grid-cols-3">
        <Card className="flex flex-col items-center justify-center py-6">
          <div className={cn("text-5xl font-semibold tabular-nums", tone)}>{h.score}</div>
          <div className="mt-1 text-xs text-muted">health score / 100</div>
        </Card>
        <Card className="md:col-span-2">
          <CardHeader><CardTitle>Static test reach</CardTitle><span className="text-[11px] text-muted">{cov.note}</span></CardHeader>
          <CardContent className="space-y-2 text-[13px]">
            <div><div className="mb-1 flex justify-between"><span>Functions called directly by tests</span><span className="tabular-nums">{cov.directly_tested} / {cov.functions} ({pct(cov.ratio_direct)})</span></div><Progress value={(cov.ratio_direct ?? 0) * 100} tone={cov.ratio_direct >= 0.4 ? "success" : "warning"} /></div>
            <div className="flex justify-between text-xs text-muted"><span>Indirectly reached (1 hop)</span><span>{cov.indirectly_reached}</span></div>
            <div className="flex justify-between text-xs text-muted"><span>Tests · files with tests</span><span>{cov.test_count} · {cov.files_with_tests}</span></div>
          </CardContent>
        </Card>
      </div>
      <Card className="mt-4">
        <CardHeader><CardTitle>Findings</CardTitle><Badge variant="outline">{h.findings.length}</Badge></CardHeader>
        <CardContent className="space-y-1.5">
          {h.findings.length === 0 && <p className="text-xs text-muted">No issues detected by the current heuristics.</p>}
          {h.findings.map((f: any, i: number) => (
            <div key={i} className="flex items-start gap-2 rounded-md border border-border px-3 py-2">
              <Badge variant={SEV[f.severity]}>{f.severity}</Badge>
              <div className="min-w-0">
                <div className="text-[13px]">{f.title}</div>
                <div className="text-[11.5px] text-muted">{f.detail}</div>
              </div>
              {f.node_id && <Link className="ml-auto shrink-0 text-xs text-accent" to={`/repos/${repo.id}/impact?node=${f.node_id}`}>impact →</Link>}
            </div>
          ))}
        </CardContent>
      </Card>
      <div className="mt-4 grid gap-4 md:grid-cols-2">
        <Card>
          <CardHeader><CardTitle>Bottlenecks (call-graph betweenness)</CardTitle></CardHeader>
          <CardContent>{h.analytics.bottleneck_functions.map((b: any) => (
            <div key={b.id} className="flex justify-between px-2 py-0.5 text-[12px]"><span className="truncate font-mono">{b.qualified_name}</span><span className="text-muted">{b.betweenness}</span></div>
          ))}{!h.analytics.bottleneck_functions.length && <p className="text-xs text-muted">None.</p>}</CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle>Large modules & classes</CardTitle></CardHeader>
          <CardContent>
            {[...h.large_files, ...h.large_classes].map((x: any) => (
              <div key={x.id} className="flex justify-between px-2 py-0.5 text-[12px]"><span className="truncate font-mono">{x.file_path ?? x.name}</span><span className="text-muted">{x.lines ? `${x.lines} lines` : `${x.methods} methods`}</span></div>
            ))}
            {!h.large_files.length && !h.large_classes.length && <p className="text-xs text-muted">No oversized modules.</p>}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
