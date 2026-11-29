import { useMutation } from "@tanstack/react-query";
import { AlertTriangle, ChevronDown, ChevronRight, FileCode2, Folder, ListTree, Search, ShieldAlert, Zap } from "lucide-react";
import { lazy, Suspense, useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { KIND_STYLE } from "@/components/graph/graphStyle";
import { Button } from "@/components/ui/button";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/overlays";
import { Badge, EmptyState, Input, Skeleton, Spinner } from "@/components/ui/primitives";
import { useFileContent, useFiles } from "@/hooks/queries";
import { useRepo } from "@/hooks/useRepo";
import { cn, fileName } from "@/lib/utils";
import { api } from "@/services/api";

const CodeViewer = lazy(() => import("@/components/repository/CodeViewer").then((m) => ({ default: m.CodeViewer })));

interface TreeNode {
  name: string;
  path: string;
  children: Map<string, TreeNode>;
  file?: { path: string; language: string | null; status: string; symbols: number };
}

function buildTree(files: { path: string; language: string | null; status: string; symbols: number }[]): TreeNode {
  const root: TreeNode = { name: "", path: "", children: new Map() };
  for (const f of files) {
    const parts = f.path.split("/");
    let cur = root;
    parts.forEach((p, i) => {
      const path = parts.slice(0, i + 1).join("/");
      if (!cur.children.has(p)) cur.children.set(p, { name: p, path, children: new Map() });
      cur = cur.children.get(p)!;
      if (i === parts.length - 1) cur.file = f;
    });
  }
  return root;
}

function TreeView({ node, depth, selected, onSelect, open, toggle }: {
  node: TreeNode; depth: number; selected: string | null; onSelect: (p: string) => void; open: Set<string>; toggle: (p: string) => void;
}) {
  const entries = [...node.children.values()].sort((a, b) => (a.file ? 1 : 0) - (b.file ? 1 : 0) || a.name.localeCompare(b.name));
  return (
    <>
      {entries.map((c) => {
        const isOpen = open.has(c.path);
        if (c.file) {
          return (
            <button key={c.path} onClick={() => onSelect(c.path)} style={{ paddingLeft: depth * 12 + 22 }}
              className={cn("flex h-6 w-full items-center gap-1.5 pr-2 text-left text-[12.5px] hover:bg-panel-2", selected === c.path && "bg-accent/12 text-accent")}>
              <FileCode2 className="h-3.5 w-3.5 shrink-0 text-muted" />
              <span className="truncate">{c.name}</span>
              {c.file.status === "error" && <AlertTriangle className="ml-auto h-3 w-3 shrink-0 text-warning" />}
            </button>
          );
        }
        return (
          <div key={c.path}>
            <button onClick={() => toggle(c.path)} style={{ paddingLeft: depth * 12 + 6 }} className="flex h-6 w-full items-center gap-1 pr-2 text-left text-[12.5px] hover:bg-panel-2">
              {isOpen ? <ChevronDown className="h-3.5 w-3.5 text-muted" /> : <ChevronRight className="h-3.5 w-3.5 text-muted" />}
              <Folder className="h-3.5 w-3.5 text-muted" />
              <span className="truncate">{c.name}</span>
            </button>
            {isOpen && <TreeView node={c} depth={depth + 1} selected={selected} onSelect={onSelect} open={open} toggle={toggle} />}
          </div>
        );
      })}
    </>
  );
}

export default function Files() {
  const repo = useRepo();
  const [params, setParams] = useSearchParams();
  const path = params.get("path");
  const line = Number(params.get("line")) || null;
  const endLine = Number(params.get("end")) || null;
  const { data: files, isLoading } = useFiles(repo.id);
  const { data: file, isLoading: loadingFile, error: fileError } = useFileContent(repo.id, path);
  const [filter, setFilter] = useState("");
  const [query, setQuery] = useState("");
  const initialDir = params.get("dir");
  const [open, setOpen] = useState<Set<string>>(() => {
    const s = new Set<string>();
    const seed = path ?? initialDir ?? "";
    const parts = seed.split("/");
    for (let i = 1; i <= parts.length; i++) s.add(parts.slice(0, i).join("/"));
    return s;
  });

  const filtered = useMemo(() => (files ?? []).filter((f) => !filter || f.path.toLowerCase().includes(filter.toLowerCase())), [files, filter]);
  const tree = useMemo(() => buildTree(filtered), [filtered]);
  const openAll = filter.length > 0;
  const search = useMutation({ mutationFn: (q: string) => api.post<any>(`/api/repositories/${repo.id}/search`, { query: q, top_k: 15 }) });

  const select = (p: string, ln?: number, end?: number) => {
    const next: Record<string, string> = { path: p };
    if (ln) next.line = String(ln);
    if (end) next.end = String(end);
    setParams(next);
  };
  const toggle = (p: string) => setOpen((s) => {
    const n = new Set(s);
    n.has(p) ? n.delete(p) : n.add(p);
    return n;
  });
  const allOpen = useMemo(() => (openAll ? new Set(filtered.flatMap((f) => f.path.split("/").map((_, i, a) => a.slice(0, i + 1).join("/")))) : open), [openAll, filtered, open]);

  return (
    <div className="flex h-full min-h-0">
      <aside className="flex w-64 shrink-0 flex-col border-r border-border">
        <div className="border-b border-border p-2">
          <Input value={filter} onChange={(e) => setFilter(e.target.value)} placeholder="Filter files…" className="h-7 text-xs" />
        </div>
        <div className="flex-1 overflow-auto py-1">
          {isLoading ? <Skeleton className="m-2 h-40" /> : <TreeView node={tree} depth={0} selected={path} onSelect={(p) => select(p)} open={allOpen} toggle={toggle} />}
        </div>
        <div className="border-t border-border px-3 py-1.5 text-[11px] text-muted">{files?.length ?? 0} indexed files · secrets & ignored files excluded</div>
      </aside>

      <section className="flex min-w-0 flex-1 flex-col">
        <div className="flex h-9 shrink-0 items-center gap-2 border-b border-border px-3 text-xs">
          {path ? (
            <>
              <span className="truncate font-mono text-[12px]">{path}</span>
              {line && <Badge variant="accent">line {line}{endLine && endLine !== line ? `–${endLine}` : ""}</Badge>}
              {file?.stale && <Badge variant="warning">changed on disk since indexing</Badge>}
              {file?.redactions ? <Badge variant="warning"><ShieldAlert className="h-3 w-3" /> {file.redactions} secret(s) redacted</Badge> : null}
              {file?.parse_errors && <Badge variant="warning" title={file.parse_errors}>parse warnings</Badge>}
              <Button asChild size="sm" variant="ghost" className="ml-auto"><Link to={`/repos/${repo.id}/impact?file=${encodeURIComponent(path)}`}><Zap /> Impact</Link></Button>
            </>
          ) : <span className="text-muted">Select a file</span>}
        </div>
        <div className="min-h-0 flex-1">
          {!path ? (
            <EmptyState className="m-6" icon={FileCode2} title="No file selected" description="Pick a file from the tree, search for code, or click a citation in the chat." />
          ) : loadingFile ? (
            <div className="p-6"><Spinner /></div>
          ) : fileError ? (
            <EmptyState className="m-6" icon={AlertTriangle} title="Cannot open file" description={(fileError as Error).message} />
          ) : file ? (
            <Suspense fallback={<div className="p-6"><Spinner /></div>}>
              <CodeViewer content={file.content} language={file.language} path={file.path} line={line} endLine={endLine} />
            </Suspense>
          ) : null}
        </div>
      </section>

      <aside className="flex w-72 shrink-0 flex-col border-l border-border">
        <Tabs defaultValue="outline" className="flex min-h-0 flex-1 flex-col">
          <div className="border-b border-border p-2">
            <TabsList className="w-full">
              <TabsTrigger value="outline" className="flex-1"><ListTree /> Symbols</TabsTrigger>
              <TabsTrigger value="search" className="flex-1"><Search /> Search</TabsTrigger>
            </TabsList>
          </div>
          <TabsContent value="outline" className="mt-0 min-h-0 flex-1 overflow-auto p-1">
            {!file?.symbols.length && <p className="p-2 text-xs text-muted">{path ? "No symbols extracted from this file." : "Open a file to see its symbols."}</p>}
            {file?.symbols.map((s) => (
              <button key={s.id} onClick={() => select(file.path, s.start_line, s.end_line)}
                className={cn("flex w-full items-center gap-2 rounded px-2 py-1 text-left hover:bg-panel-2", line === s.start_line && "bg-panel-2")}>
                <span className="h-2 w-2 shrink-0 rounded-sm" style={{ background: KIND_STYLE[s.kind]?.color }} />
                <span className="truncate font-mono text-[12px]">{s.qualified_name}</span>
                <span className="ml-auto shrink-0 text-[10.5px] text-muted">{s.start_line}</span>
              </button>
            ))}
          </TabsContent>
          <TabsContent value="search" className="mt-0 flex min-h-0 flex-1 flex-col">
            <form className="border-b border-border p-2" onSubmit={(e) => { e.preventDefault(); if (query.trim()) search.mutate(query); }}>
              <Input value={query} onChange={(e) => setQuery(e.target.value)} placeholder="Semantic + keyword + graph search" className="h-7 text-xs" />
            </form>
            <div className="min-h-0 flex-1 overflow-auto p-1">
              {search.isPending && <Spinner className="m-2" />}
              {search.data?.warnings?.map((w: string) => <p key={w} className="px-2 py-1 text-[11px] text-warning">{w}</p>)}
              {search.data?.chunks.map((c: any) => (
                <button key={c.id} onClick={() => select(c.file_path, c.start_line, c.end_line)} className="w-full rounded px-2 py-1.5 text-left hover:bg-panel-2">
                  <div className="flex items-center gap-1.5">
                    <span className="truncate font-mono text-[12px]">{c.symbol_name ?? fileName(c.file_path)}</span>
                    <span className="ml-auto flex shrink-0 gap-0.5">{Object.keys(c.ranks).map((k) => <Badge key={k} variant="outline" className="px-1 text-[9.5px]">{k[0].toUpperCase()}</Badge>)}</span>
                  </div>
                  <div className="truncate text-[11px] text-muted">{c.file_path}:{c.start_line}</div>
                </button>
              ))}
            </div>
          </TabsContent>
        </Tabs>
      </aside>
    </div>
  );
}
