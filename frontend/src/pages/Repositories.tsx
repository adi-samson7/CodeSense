import { useMutation, useQueryClient } from "@tanstack/react-query";
import { FolderGit2, MoreHorizontal, Package, Plus, RefreshCw, RotateCcw, Square, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { ImportDialog } from "@/components/repository/ImportDialog";
import { GithubIcon as Github } from "@/components/ui/icons";
import { StatusBadge } from "@/components/repository/StatusBadge";
import { Button } from "@/components/ui/button";
import { DropdownMenu, DropdownMenuContent, DropdownMenuItem, DropdownMenuSeparator, DropdownMenuTrigger } from "@/components/ui/overlays";
import { Badge, Card, EmptyState, PageHeader, Progress, Skeleton } from "@/components/ui/primitives";
import { useIndexStatus, useRepositories } from "@/hooks/queries";
import { formatNumber, timeAgo } from "@/lib/utils";
import { api } from "@/services/api";
import type { Repository } from "@/types";

const SOURCE_ICON = { local: FolderGit2, zip: Package, github: Github };

function RepoRow({ repo }: { repo: Repository }) {
  const qc = useQueryClient();
  const { data: status } = useIndexStatus(repo.status === "indexing" ? repo.id : undefined);
  const job = status?.job;
  const refresh = () => {
    qc.invalidateQueries({ queryKey: ["repos"] });
    qc.invalidateQueries({ queryKey: ["index-status", repo.id] });
  };
  const index = useMutation({ mutationFn: (full: boolean) => api.post(`/api/repositories/${repo.id}/index`, { full }), onSuccess: refresh, onError: (e) => toast.error((e as Error).message) });
  const cancel = useMutation({ mutationFn: () => api.post(`/api/repositories/${repo.id}/index/${job!.id}/cancel`), onSuccess: refresh });
  const retry = useMutation({ mutationFn: () => api.post(`/api/repositories/${repo.id}/index/retry`), onSuccess: refresh });
  const remove = useMutation({
    mutationFn: () => api.del(`/api/repositories/${repo.id}`),
    onSuccess: () => {
      toast.success(`Removed ${repo.name}`);
      refresh();
    },
    onError: (e) => toast.error((e as Error).message),
  });
  const Icon = SOURCE_ICON[repo.source_type];
  const langs = Object.keys(repo.languages).slice(0, 4);

  return (
    <div className="grid grid-cols-[1fr_auto] items-center gap-4 border-b border-border px-4 py-3 last:border-0 lg:grid-cols-[minmax(0,2fr)_repeat(4,minmax(70px,auto))_140px_auto]">
      <div className="min-w-0">
        <Link to={`/repos/${repo.id}`} className="flex items-center gap-2 text-[13.5px] font-medium hover:text-accent">
          <Icon className="h-4 w-4 shrink-0 text-muted" /> <span className="truncate">{repo.name}</span>
          {repo.branch && <Badge variant="outline">{repo.branch}</Badge>}
        </Link>
        <div className="mt-0.5 truncate font-mono text-[11px] text-muted">{repo.source}</div>
        <div className="mt-1 flex flex-wrap gap-1">{langs.map((l) => <Badge key={l}>{l}</Badge>)}</div>
        {repo.status === "indexing" && job && (
          <div className="mt-2 max-w-md">
            <Progress value={job.progress * 100} />
            <div className="mt-0.5 truncate text-[11px] text-muted">{job.phase} · {job.message}</div>
          </div>
        )}
        {repo.error && repo.status !== "indexing" && <div className="mt-1 line-clamp-2 text-[11px] text-warning">{repo.error}</div>}
      </div>
      <div className="hidden text-right text-xs lg:block"><div className="tabular-nums">{formatNumber(repo.file_count)}</div><div className="text-[11px] text-muted">files</div></div>
      <div className="hidden text-right text-xs lg:block"><div className="tabular-nums">{formatNumber(repo.function_count)}</div><div className="text-[11px] text-muted">functions</div></div>
      <div className="hidden text-right text-xs lg:block"><div className="tabular-nums">{formatNumber(repo.class_count)}</div><div className="text-[11px] text-muted">classes</div></div>
      <div className="hidden text-right text-xs lg:block"><div className="tabular-nums">{formatNumber(repo.module_count)}</div><div className="text-[11px] text-muted">modules</div></div>
      <div className="hidden text-xs lg:block">
        <StatusBadge status={repo.status} />
        <div className="mt-1 text-[11px] text-muted">indexed {timeAgo(repo.last_indexed_at)}</div>
      </div>
      <DropdownMenu>
        <DropdownMenuTrigger asChild><Button variant="ghost" size="icon-sm" aria-label="Repository actions"><MoreHorizontal /></Button></DropdownMenuTrigger>
        <DropdownMenuContent align="end">
          {repo.status === "indexing" && job ? (
            <DropdownMenuItem onSelect={() => cancel.mutate()}><Square /> Cancel indexing</DropdownMenuItem>
          ) : (
            <>
              <DropdownMenuItem onSelect={() => index.mutate(false)}><RefreshCw /> Re-index changes</DropdownMenuItem>
              <DropdownMenuItem onSelect={() => index.mutate(true)}><RotateCcw /> Full re-index</DropdownMenuItem>
              {(repo.status === "failed" || repo.status === "cancelled") && <DropdownMenuItem onSelect={() => retry.mutate()}><RotateCcw /> Retry last job</DropdownMenuItem>}
            </>
          )}
          <DropdownMenuSeparator />
          <DropdownMenuItem className="text-danger" onSelect={() => { if (confirm(`Remove ${repo.name}? Graph, vectors and chat history are deleted. Local source folders are not touched.`)) remove.mutate(); }}>
            <Trash2 /> Remove
          </DropdownMenuItem>
        </DropdownMenuContent>
      </DropdownMenu>
    </div>
  );
}

export default function Repositories() {
  const { data, isLoading } = useRepositories();
  const [params, setParams] = useSearchParams();
  const [open, setOpen] = useState(false);
  const initialTab = params.get("import") === "sample" ? "sample" : "local";
  useEffect(() => {
    if (params.get("import")) setOpen(true);
  }, [params]);

  return (
    <div className="mx-auto max-w-7xl p-6">
      <PageHeader
        title="Repositories"
        description="Each repository has an isolated knowledge graph, vector collection and chat history."
        actions={<Button onClick={() => setOpen(true)}><Plus /> Import repository</Button>}
      />
      {isLoading ? <Skeleton className="h-40" /> : !data?.length ? (
        <EmptyState icon={FolderGit2} title="No repositories" description="Import a local folder, ZIP archive or GitHub repository to get started." action={<Button onClick={() => setOpen(true)}><Plus /> Import</Button>} />
      ) : (
        <Card>{data.map((r) => <RepoRow key={r.id} repo={r} />)}</Card>
      )}
      <ImportDialog key={initialTab + String(open)} open={open} initialTab={initialTab} onOpenChange={(v) => { setOpen(v); if (!v) setParams({}); }} />
    </div>
  );
}
