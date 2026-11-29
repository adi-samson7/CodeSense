import { Bot, Boxes, FileCode2, GitFork, Network, RefreshCw, RotateCcw, Waypoints, Zap } from "lucide-react";
import { Link } from "react-router-dom";
import { CodeGraph } from "@/components/graph/CodeGraph";
import { StatusBadge } from "@/components/repository/StatusBadge";
import { Button } from "@/components/ui/button";
import { Badge, Card, CardContent, CardHeader, CardTitle, PageHeader, Progress, Skeleton, Stat } from "@/components/ui/primitives";
import { useIndexStatus, useOverview, useStartIndex } from "@/hooks/queries";
import { useRepo } from "@/hooks/useRepo";
import { formatNumber, timeAgo } from "@/lib/utils";

export default function RepositoryOverview() {
  const repo = useRepo();
  const { data, isLoading } = useOverview(repo.id);
  const { data: status } = useIndexStatus(repo.id);
  const start = useStartIndex(repo.id);
  const job = status?.job;
  const langs = Object.entries(repo.languages);
  const totalLines = langs.reduce((a, [, v]) => a + v.lines, 0) || 1;
  const a = data?.analytics;

  return (
    <div className="mx-auto max-w-7xl p-6">
      <PageHeader
        title={repo.name}
        description={<span className="font-mono text-xs">{repo.source}{repo.branch ? ` @ ${repo.branch}` : ""}</span>}
        actions={
          <>
            <StatusBadge status={repo.status} />
            <Button variant="secondary" disabled={repo.status === "indexing"} onClick={() => start.mutate(false)}><RefreshCw /> Re-index changes</Button>
            <Button variant="ghost" disabled={repo.status === "indexing"} onClick={() => start.mutate(true)}><RotateCcw /> Full</Button>
          </>
        }
      />
      {repo.status === "indexing" && job && (
        <Card className="mb-4 px-4 py-3">
          <div className="mb-1.5 flex justify-between text-xs"><span>{job.phase}: {job.message}</span><span className="tabular-nums text-muted">{Math.round(job.progress * 100)}%</span></div>
          <Progress value={job.progress * 100} />
        </Card>
      )}
      <div className="grid grid-cols-2 gap-3 md:grid-cols-5">
        <Stat label="Files" value={formatNumber(repo.file_count)} icon={FileCode2} hint={`${formatNumber(repo.stats.lines)} lines`} />
        <Stat label="Functions" value={formatNumber(repo.function_count)} icon={Zap} />
        <Stat label="Classes" value={formatNumber(repo.class_count)} icon={Boxes} />
        <Stat label="Modules" value={formatNumber(repo.module_count)} icon={Network} />
        <Stat label="Endpoints" value={formatNumber(repo.stats.endpoints)} icon={GitFork} hint={`${repo.stats.tests ?? 0} tests · ${repo.stats.db_models ?? 0} DB models`} />
      </div>

      <div className="mt-4 grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader>
            <div><CardTitle>Architecture overview</CardTitle><p className="mt-0.5 text-xs text-muted">Module dependencies aggregated from resolved imports</p></div>
            <Button asChild size="sm" variant="ghost"><Link to={`/repos/${repo.id}/graph?view=modules`}>Open in graph</Link></Button>
          </CardHeader>
          <CardContent className="h-[340px] p-0">
            {isLoading ? <Skeleton className="m-4 h-[300px]" /> : (
              <CodeGraph
                layout="dagre"
                minimap={false}
                nodes={(data?.modules ?? []).map((m: any) => ({ id: m.id, kind: "Module", name: m.name, file_path: m.path, props: {} }))}
                edges={(data?.module_edges ?? []).map((e: any) => ({ id: `${e.source}-${e.target}`, source: e.source, target: e.target, type: "DEPENDS_ON" }))}
              />
            )}
          </CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle>Language distribution</CardTitle></CardHeader>
          <CardContent className="space-y-2">
            {langs.map(([k, v]) => (
              <div key={k}>
                <div className="mb-0.5 flex justify-between text-xs"><span>{k}</span><span className="tabular-nums text-muted">{v.files} files · {formatNumber(v.lines)} lines</span></div>
                <Progress value={(v.lines / totalLines) * 100} />
              </div>
            ))}
          </CardContent>
        </Card>
      </div>

      <div className="mt-4 grid gap-4 lg:grid-cols-3">
        <Card>
          <CardHeader><CardTitle>Folder structure</CardTitle></CardHeader>
          <CardContent className="space-y-1">
            {(data?.top_level ?? []).map((d: any) => (
              <Link key={d.name} to={`/repos/${repo.id}/files?dir=${encodeURIComponent(d.name)}`} className="flex items-center justify-between rounded px-2 py-1 text-[13px] hover:bg-panel-2">
                <span className="font-mono text-[12.5px]">{d.name}/</span><span className="text-[11px] text-muted">{d.files} files · {formatNumber(d.lines)} lines</span>
              </Link>
            ))}
          </CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle>Important modules</CardTitle></CardHeader>
          <CardContent className="space-y-1">
            {(a?.central_files ?? []).slice(0, 8).map((f: any) => (
              <Link key={f.id} to={`/repos/${repo.id}/files?path=${encodeURIComponent(f.file_path)}`} className="flex items-center justify-between rounded px-2 py-1 hover:bg-panel-2">
                <span className="truncate font-mono text-[12px]">{f.file_path}</span><Badge variant="outline">PR {f.pagerank}</Badge>
              </Link>
            ))}
            {!a?.central_files?.length && <p className="text-xs text-muted">No import relationships detected.</p>}
          </CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle>Dependency metrics</CardTitle></CardHeader>
          <CardContent className="space-y-1.5 text-[13px]">
            <div className="flex justify-between"><span className="text-muted">Import graph</span><span className="tabular-nums">{a?.file_graph.nodes ?? 0} files · {a?.file_graph.edges ?? 0} imports</span></div>
            <div className="flex justify-between"><span className="text-muted">Call graph</span><span className="tabular-nums">{a?.call_graph.nodes ?? 0} · {a?.call_graph.edges ?? 0} calls</span></div>
            <div className="flex justify-between"><span className="text-muted">Circular imports</span><span className={a?.cycles?.length ? "text-warning" : ""}>{a?.cycles?.length ?? 0}</span></div>
            <div className="flex justify-between"><span className="text-muted">Max dependency depth</span><span>{a?.dependency_depth.max_depth ?? 0}</span></div>
            <div className="flex justify-between"><span className="text-muted">Isolated files</span><span>{a?.isolated_count ?? 0}</span></div>
            <div className="border-t border-border pt-2 text-xs text-muted">
              Last index: {timeAgo(repo.last_indexed_at)}
              {data?.recent_changes && <> · +{data.recent_changes.added} ~{data.recent_changes.modified} −{data.recent_changes.deleted} files</>}
              {repo.stats.parse_errors ? <> · <span className="text-warning">{repo.stats.parse_errors} parse errors</span></> : null}
            </div>
          </CardContent>
        </Card>
      </div>

      <div className="mt-4 grid grid-cols-2 gap-3 md:grid-cols-4">
        {[
          { to: "chat", icon: Bot, t: "Ask the codebase", d: "Hybrid GraphRAG chat with citations" },
          { to: "graph", icon: Network, t: "Explore the graph", d: "Calls, imports, inheritance, APIs" },
          { to: "impact", icon: Zap, t: "Impact analysis", d: "What could break if this changes?" },
          { to: "flow", icon: Waypoints, t: "Trace a flow", d: "Follow a request through the code" },
        ].map((x) => (
          <Link key={x.to} to={`/repos/${repo.id}/${x.to}`} className="rounded-lg border border-border bg-panel px-4 py-3 transition hover:border-accent/40">
            <x.icon className="h-4 w-4 text-accent" />
            <div className="mt-2 text-[13px] font-medium">{x.t}</div>
            <div className="text-xs text-muted">{x.d}</div>
          </Link>
        ))}
      </div>
    </div>
  );
}
