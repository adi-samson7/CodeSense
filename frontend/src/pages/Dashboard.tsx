import { Activity, Bot, Boxes, FileCode2, FolderGit2, GitFork, Network, Plus, Sparkles, Zap } from "lucide-react";
import { Link } from "react-router-dom";
import { Button } from "@/components/ui/button";
import { Badge, Card, CardContent, CardHeader, CardTitle, EmptyState, PageHeader, Progress, Skeleton, Stat } from "@/components/ui/primitives";
import { StatusBadge } from "@/components/repository/StatusBadge";
import { useDashboard } from "@/hooks/queries";
import { formatNumber, timeAgo } from "@/lib/utils";

export default function Dashboard() {
  const { data, isLoading } = useDashboard();
  const t = data?.totals;
  const langs = Object.entries((data?.languages ?? {}) as Record<string, number>);
  const maxLang = Math.max(1, ...langs.map(([, v]) => v));

  return (
    <div className="mx-auto max-w-7xl p-6">
      <PageHeader
        title="Overview"
        description="Codebase intelligence across your indexed repositories."
        actions={<Button asChild><Link to="/repositories?import=1"><Plus /> Import repository</Link></Button>}
      />
      {isLoading ? (
        <div className="grid grid-cols-2 gap-3 md:grid-cols-4">{Array.from({ length: 8 }).map((_, i) => <Skeleton key={i} className="h-20" />)}</div>
      ) : !t?.repositories ? (
        <EmptyState
          icon={FolderGit2}
          title="No repositories yet"
          description="Import a local folder, a ZIP archive or a GitHub repository. Or start with the bundled demo repository to explore every feature."
          action={<div className="flex gap-2"><Button asChild><Link to="/repositories?import=1"><Plus /> Import repository</Link></Button>
            <Button asChild variant="secondary"><Link to="/repositories?import=sample"><Sparkles /> Try the demo repo</Link></Button></div>}
        />
      ) : (
        <>
          <div className="grid grid-cols-2 gap-3 md:grid-cols-4">
            <Stat label="Repositories" value={formatNumber(t.repositories)} icon={FolderGit2} />
            <Stat label="Indexed files" value={formatNumber(t.files)} icon={FileCode2} hint={`${formatNumber(t.chunks)} searchable chunks`} />
            <Stat label="Functions & methods" value={formatNumber(t.functions)} icon={Zap} />
            <Stat label="Classes & interfaces" value={formatNumber(t.classes)} icon={Boxes} hint={`${formatNumber(t.modules)} modules`} />
            <Stat label="Graph nodes" value={formatNumber(t.graph_nodes)} icon={Network} />
            <Stat label="Graph relationships" value={formatNumber(t.graph_edges)} icon={GitFork} />
            <Stat label="API endpoints" value={formatNumber(t.endpoints)} icon={Activity} />
            <Stat label="Languages" value={langs.length} icon={FileCode2} hint={langs.slice(0, 3).map(([k]) => k).join(", ")} />
          </div>

          <div className="mt-4 grid gap-4 lg:grid-cols-3">
            <Card className="lg:col-span-2">
              <CardHeader><CardTitle>Recent repositories</CardTitle><Link to="/repositories" className="text-xs text-muted hover:text-foreground">View all</Link></CardHeader>
              <CardContent className="space-y-1">
                {data.recent_repositories.map((r: any) => (
                  <Link key={r.id} to={`/repos/${r.id}`} className="flex items-center gap-3 rounded-md px-2 py-2 hover:bg-panel-2">
                    <FolderGit2 className="h-4 w-4 text-muted" />
                    <div className="min-w-0 flex-1">
                      <div className="truncate text-[13px] font-medium">{r.name}</div>
                      <div className="text-[11px] text-muted">{r.file_count} files · {r.languages.join(", ") || "—"} · indexed {timeAgo(r.last_indexed_at)}</div>
                    </div>
                    <StatusBadge status={r.status} />
                  </Link>
                ))}
              </CardContent>
            </Card>
            <Card>
              <CardHeader><CardTitle>Languages</CardTitle></CardHeader>
              <CardContent className="space-y-2">
                {langs.slice(0, 10).map(([k, v]) => (
                  <div key={k}>
                    <div className="mb-0.5 flex justify-between text-xs"><span>{k}</span><span className="tabular-nums text-muted">{v} files</span></div>
                    <Progress value={(v / maxLang) * 100} />
                  </div>
                ))}
              </CardContent>
            </Card>
          </div>

          <div className="mt-4 grid gap-4 lg:grid-cols-3">
            <Card>
              <CardHeader><CardTitle>Recent conversations</CardTitle></CardHeader>
              <CardContent className="space-y-1">
                {data.recent_sessions.length === 0 && <p className="text-xs text-muted">No conversations yet.</p>}
                {data.recent_sessions.map((s: any) => (
                  <Link key={s.id} to={`/repos/${s.repo_id}/chat?session=${s.id}`} className="flex items-center gap-2 rounded-md px-2 py-1.5 hover:bg-panel-2">
                    <Bot className="h-3.5 w-3.5 text-muted" />
                    <span className="truncate text-[13px]">{s.title}</span>
                    <span className="ml-auto shrink-0 text-[11px] text-muted">{timeAgo(s.updated_at)}</span>
                  </Link>
                ))}
              </CardContent>
            </Card>
            <Card>
              <CardHeader><CardTitle>Recent analysis</CardTitle></CardHeader>
              <CardContent className="space-y-1">
                {data.recent_reports.length === 0 && <p className="text-xs text-muted">Run an impact analysis, flow trace or bug investigation.</p>}
                {data.recent_reports.map((r: any) => (
                  <Link key={r.id} to={`/repos/${r.repo_id}/${{ impact: "impact", flow: "flow", bug: "bugs", docs: "docs" }[r.kind as string] ?? ""}?report=${r.id}`} className="flex items-center gap-2 rounded-md px-2 py-1.5 hover:bg-panel-2">
                    <Badge variant="outline">{r.kind}</Badge>
                    <span className="truncate text-[13px]">{r.title}</span>
                    <span className="ml-auto shrink-0 text-[11px] text-muted">{timeAgo(r.created_at)}</span>
                  </Link>
                ))}
              </CardContent>
            </Card>
            <Card>
              <CardHeader><CardTitle>Indexing activity</CardTitle></CardHeader>
              <CardContent className="space-y-2">
                {data.indexing_activity.map((j: any) => (
                  <div key={j.id} className="text-xs">
                    <div className="flex items-center gap-2">
                      <span className="truncate font-medium">{j.repo_name}</span>
                      <StatusBadge status={j.status} />
                      <span className="ml-auto text-[11px] text-muted">{timeAgo(j.created_at)}</span>
                    </div>
                    {j.status === "running" ? <Progress className="mt-1" value={j.progress * 100} /> : j.changes && (
                      <div className="mt-0.5 text-[11px] text-muted">+{j.changes.added} ~{j.changes.modified} −{j.changes.deleted} files</div>
                    )}
                  </div>
                ))}
              </CardContent>
            </Card>
          </div>
        </>
      )}
    </div>
  );
}
