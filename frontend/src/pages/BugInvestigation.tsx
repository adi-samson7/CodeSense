import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Bug, FileCode2, FlaskConical, Search } from "lucide-react";
import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { NarrativePanel } from "@/components/analysis/NarrativePanel";
import { ReportHistory } from "@/components/analysis/ReportHistory";
import { Button } from "@/components/ui/button";
import { Badge, Card, CardContent, CardHeader, CardTitle, ErrorNote, Field, Input, PageHeader, Spinner, Textarea } from "@/components/ui/primitives";
import { useRepo } from "@/hooks/useRepo";
import { api } from "@/services/api";

export default function BugInvestigation() {
  const repo = useRepo();
  const qc = useQueryClient();
  const [params, setParams] = useSearchParams();
  const [description, setDescription] = useState("");
  const [trace, setTrace] = useState("");
  const [file, setFile] = useState("");
  const [line, setLine] = useState("");
  const reportId = params.get("report");

  const run = useMutation({
    mutationFn: () => api.post<any>(`/api/repositories/${repo.id}/bug-investigation`, { description, stack_trace: trace, file: file || undefined, line: line ? Number(line) : undefined }),
    onSuccess: (r) => {
      setParams({ report: r.report_id });
      qc.setQueryData(["report", repo.id, r.report_id], { id: r.report_id, result: r });
      qc.invalidateQueries({ queryKey: ["reports", repo.id, "bug"] });
    },
  });
  const { data: saved } = useQuery({ queryKey: ["report", repo.id, reportId], queryFn: () => api.get<any>(`/api/repositories/${repo.id}/reports/${reportId}`), enabled: !!reportId });
  const rep = saved?.result;

  return (
    <div className="mx-auto max-w-7xl p-6">
      <PageHeader icon={Bug} title="Bug investigation" description="Describe the problem or paste a stack trace. CodeSense maps frames to code, gathers connected context and suggests root causes. It never edits your files."
        actions={<ReportHistory repoId={repo.id} kind="bug" onOpen={(id) => setParams({ report: id })} />} />
      <Card>
        <CardContent className="grid gap-3 pt-4 lg:grid-cols-2">
          <div className="space-y-3">
            <Field label="What is going wrong?"><Textarea rows={4} value={description} onChange={(e) => setDescription(e.target.value)} placeholder="e.g. GET /api/users/{id} returns 500 when the token is missing" /></Field>
            <div className="grid grid-cols-[1fr_100px] gap-2">
              <Field label="File (optional)"><Input value={file} onChange={(e) => setFile(e.target.value)} placeholder="backend/app/main.py" /></Field>
              <Field label="Line"><Input value={line} onChange={(e) => setLine(e.target.value.replace(/\D/g, ""))} placeholder="42" /></Field>
            </div>
          </div>
          <Field label="Stack trace (Python, JS/TS, Java, C#, Go, Rust)">
            <Textarea rows={8} value={trace} onChange={(e) => setTrace(e.target.value)} className="font-mono text-[11.5px]" placeholder={'Traceback (most recent call last):\n  File "app/main.py", line 23, in get_user\n...'} />
          </Field>
          <div className="lg:col-span-2 flex justify-end">
            <Button onClick={() => run.mutate()} disabled={run.isPending || !(description.trim() || trace.trim() || file.trim())}>
              {run.isPending ? <Spinner className="h-3.5 w-3.5 text-accent-foreground" /> : <Search />} Investigate
            </Button>
          </div>
        </CardContent>
      </Card>
      <ErrorNote error={run.error} className="mt-3" />
      {rep && !run.isPending && (
        <div className="mt-4 space-y-4">
          <div className="grid gap-4 lg:grid-cols-3">
            <Card className="lg:col-span-2">
              <CardHeader>
                <CardTitle>Stack frames</CardTitle>
                <span className="text-[11px] text-muted">{rep.in_repo_frames} of {rep.frames.length} frames are in this repository</span>
              </CardHeader>
              <CardContent className="space-y-1">
                {rep.errors.map((e: any, i: number) => <div key={i} className="mb-2 rounded-md border border-danger/30 bg-danger/10 px-2.5 py-1.5 font-mono text-[12px] text-danger">{e.type}: {e.message}</div>)}
                {rep.frames.length === 0 && <p className="text-xs text-muted">No stack frames parsed — using the description for retrieval.</p>}
                {rep.frames.map((f: any, i: number) => (
                  <div key={i} className="flex items-center gap-2 rounded px-2 py-1 text-[12px]">
                    <Badge variant={f.in_repo ? "accent" : "outline"}>{f.in_repo ? "repo" : "external"}</Badge>
                    {f.in_repo ? (
                      <Link to={`/repos/${repo.id}/files?path=${encodeURIComponent(f.repo_path)}&line=${f.line}`} className="truncate font-mono hover:text-accent">{f.repo_path}:{f.line}</Link>
                    ) : <span className="truncate font-mono text-muted">{f.path}:{f.line}</span>}
                    {f.symbol && <span className="truncate font-mono text-[11.5px] text-foreground/80">in {f.symbol.qualified_name}</span>}
                    {!f.symbol && f.function && <span className="text-[11px] text-muted">{f.function}</span>}
                  </div>
                ))}
              </CardContent>
            </Card>
            <Card>
              <CardHeader><CardTitle>Connected code</CardTitle></CardHeader>
              <CardContent className="space-y-1">
                {rep.related.map((r: any) => (
                  <Link key={r.id} to={`/repos/${repo.id}/files?path=${encodeURIComponent(r.file_path ?? "")}&line=${r.line ?? 1}`} className="flex items-center gap-2 rounded px-2 py-0.5 hover:bg-panel-2">
                    <Badge variant="outline">{r.relation}</Badge><span className="truncate font-mono text-[11.5px]">{r.name}</span>
                  </Link>
                ))}
                {rep.tests.length > 0 && <div className="pt-2 text-xs font-medium"><FlaskConical className="mr-1 inline h-3.5 w-3.5" />Related tests</div>}
                {rep.tests.map((t: any) => <div key={t.id} className="truncate px-2 font-mono text-[11.5px] text-foreground/85">{t.name} <span className="text-muted">{t.file_path}</span></div>)}
              </CardContent>
            </Card>
          </div>
          <Card>
            <CardHeader><CardTitle className="flex items-center gap-1.5"><FileCode2 className="h-3.5 w-3.5" /> Retrieved evidence</CardTitle><span className="text-[11px] text-muted">strategy: {rep.retrieval.strategy.intent}</span></CardHeader>
            <CardContent className="grid gap-1 md:grid-cols-2">
              {rep.retrieval.chunks.map((c: any) => (
                <Link key={c.id} to={`/repos/${repo.id}/files?path=${encodeURIComponent(c.file_path)}&line=${c.start_line}&end=${c.end_line}`} className="truncate rounded px-2 py-1 font-mono text-[11.5px] hover:bg-panel-2">
                  {c.file_path}:{c.start_line} <span className="text-muted">{c.symbol_name}</span>
                </Link>
              ))}
            </CardContent>
          </Card>
          <NarrativePanel repoId={repo.id} path={`/api/repositories/${repo.id}/reports/${reportId}/explain`} saved={rep.narrative} title="Root-cause analysis" buttonLabel="Analyse root cause" />
        </div>
      )}
    </div>
  );
}
