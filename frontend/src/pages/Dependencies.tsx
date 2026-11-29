import { useQuery } from "@tanstack/react-query";
import { Boxes, RefreshCcw } from "lucide-react";
import { Link } from "react-router-dom";
import { CodeGraph } from "@/components/graph/CodeGraph";
import { Badge, Card, CardContent, CardHeader, CardTitle, PageHeader, Skeleton } from "@/components/ui/primitives";
import { useAnalytics, useGraph } from "@/hooks/queries";
import { useRepo } from "@/hooks/useRepo";
import { api } from "@/services/api";

function FileLink({ repoId, f, children }: { repoId: string; f: any; children?: React.ReactNode }) {
  return (
    <Link to={`/repos/${repoId}/files?path=${encodeURIComponent(f.file_path ?? "")}${f.start_line ? `&line=${f.start_line}` : ""}`} className="flex items-center gap-2 rounded px-2 py-1 hover:bg-panel-2">
      <span className="truncate font-mono text-[12px]">{f.qualified_name && f.kind !== "File" ? f.qualified_name : f.file_path}</span>
      <span className="ml-auto flex shrink-0 gap-1">{children}</span>
    </Link>
  );
}

export default function Dependencies() {
  const repo = useRepo();
  const { data: a, isLoading } = useAnalytics(repo.id);
  const { data: files } = useGraph(repo.id, "files", { limit: 250 });
  const { data: ext } = useQuery({
    queryKey: ["external", repo.id],
    queryFn: () => api.get<any>(`/api/repositories/${repo.id}/graph`, { view: "custom", node_kinds: ["ExternalDependency", "File"], edge_types: ["IMPORTS", "DEPENDS_ON", "USES"], limit: 3000 }),
  });
  const externals = (ext?.nodes ?? []).filter((n: any) => n.kind === "ExternalDependency").map((n: any) => ({
    ...n, users: (ext?.edges ?? []).filter((e: any) => e.target === n.id).length,
  })).sort((x: any, y: any) => y.users - x.users);

  if (isLoading || !a) return <div className="p-6"><Skeleton className="h-96" /></div>;
  return (
    <div className="mx-auto max-w-7xl p-6">
      <PageHeader icon={Boxes} title="Dependencies" description="Import graph metrics computed with NetworkX over resolved relationships." />
      <div className="grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader><CardTitle>File dependency graph</CardTitle><Link className="text-xs text-muted hover:text-foreground" to={`/repos/${repo.id}/graph?view=files`}>Open explorer</Link></CardHeader>
          <CardContent className="h-[380px] p-0"><CodeGraph nodes={files?.nodes ?? []} edges={files?.edges ?? []} minimap={false} /></CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle className="flex items-center gap-1.5"><RefreshCcw className="h-3.5 w-3.5" /> Circular imports</CardTitle><Badge variant={a.cycles.length ? "warning" : "success"}>{a.cycles.length}</Badge></CardHeader>
          <CardContent className="max-h-[380px] space-y-2 overflow-auto">
            {a.cycles.length === 0 && <p className="text-xs text-muted">No import cycles detected.</p>}
            {a.cycles.map((c: any[], i: number) => (
              <div key={i} className="rounded-md border border-border p-2 font-mono text-[11.5px]">
                {c.map((n, j) => <div key={j}>{j > 0 && <span className="text-muted">↳ </span>}{n.file_path}</div>)}
                <div><span className="text-muted">↳ </span>{c[0].file_path}</div>
              </div>
            ))}
          </CardContent>
        </Card>
      </div>
      <div className="mt-4 grid gap-4 lg:grid-cols-3">
        <Card>
          <CardHeader><CardTitle>Most connected files</CardTitle></CardHeader>
          <CardContent>{a.most_connected_files.map((f: any) => <FileLink key={f.id} repoId={repo.id} f={f}><Badge variant="outline">in {f.fan_in}</Badge><Badge variant="outline">out {f.fan_out}</Badge></FileLink>)}</CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle>Most depended-upon functions</CardTitle></CardHeader>
          <CardContent>{a.most_called_functions.map((f: any) => <FileLink key={f.id} repoId={repo.id} f={f}><Badge variant="accent">{f.callers} callers</Badge></FileLink>)}</CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle>High coupling</CardTitle><span className="text-[11px] text-muted">fan-in × fan-out</span></CardHeader>
          <CardContent>{a.high_coupling.map((f: any) => <FileLink key={f.id} repoId={repo.id} f={f}><Badge variant={f.score >= 12 ? "warning" : "outline"}>{f.score}</Badge><Badge variant="outline">I={f.instability}</Badge></FileLink>)}</CardContent>
        </Card>
      </div>
      <div className="mt-4 grid gap-4 lg:grid-cols-3">
        <Card>
          <CardHeader><CardTitle>Longest dependency chain</CardTitle><Badge variant="outline">{a.dependency_depth.max_depth} levels</Badge></CardHeader>
          <CardContent className="space-y-0.5">{a.dependency_depth.chain.map((f: any, i: number) => <div key={f.id} className="font-mono text-[11.5px]" style={{ paddingLeft: i * 8 }}>{i > 0 && "↳ "}{f.file_path}</div>)}</CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle>External dependencies</CardTitle><Badge variant="outline">{externals.length}</Badge></CardHeader>
          <CardContent className="max-h-72 overflow-auto">
            {externals.map((x: any) => <div key={x.id} className="flex items-center justify-between px-2 py-0.5 text-[12px]"><span className="font-mono">{x.name}</span><span className="text-[11px] text-muted">{x.users} importer{x.users === 1 ? "" : "s"}</span></div>)}
          </CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle>Isolated files</CardTitle><Badge variant="outline">{a.isolated_count}</Badge></CardHeader>
          <CardContent className="max-h-72 overflow-auto">
            <p className="mb-1 text-[11px] text-muted">Code files with no resolved imports in or out (entry points, scripts or dead code).</p>
            {a.isolated_files.map((f: any) => <FileLink key={f.id} repoId={repo.id} f={f} />)}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
