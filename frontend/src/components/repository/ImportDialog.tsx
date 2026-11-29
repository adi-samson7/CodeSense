import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ArrowUp, Folder, FolderGit2, Package, Sparkles, Upload } from "lucide-react";
import { GithubIcon as Github } from "@/components/ui/icons";
import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, Select, Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/overlays";
import { Badge, ErrorNote, Field, Input, Spinner, Textarea } from "@/components/ui/primitives";
import { api } from "@/services/api";
import { useAppStore } from "@/stores/app";
import type { Repository } from "@/types";

function FolderBrowser({ onPick }: { onPick: (p: string) => void }) {
  const [path, setPath] = useState<string | null>(null);
  const { data, isLoading, error } = useQuery({
    queryKey: ["browse", path],
    queryFn: () => api.get<any>("/api/fs/browse", { path: path ?? undefined }),
  });
  return (
    <div className="rounded-md border border-border">
      <div className="flex items-center gap-2 border-b border-border px-2 py-1.5 text-xs">
        <Button size="icon-sm" variant="ghost" disabled={!data?.parent && !data?.path} onClick={() => setPath(data?.parent ?? null)} aria-label="Up"><ArrowUp /></Button>
        <span className="truncate font-mono text-[11.5px] text-muted">{data?.path ?? "Locations"}</span>
        {data?.project_markers?.length ? <Badge variant="success" className="ml-auto">{data.project_markers.join(" · ")}</Badge> : null}
      </div>
      <div className="h-48 overflow-auto p-1">
        {isLoading && <Spinner className="m-2" />}
        <ErrorNote error={error} />
        {data?.directories?.map((d: any) => (
          <button key={d.path} onClick={() => setPath(d.path)} onDoubleClick={() => onPick(d.path)}
            className="flex w-full items-center gap-2 rounded px-2 py-1 text-left text-[13px] hover:bg-panel-2">
            <Folder className="h-3.5 w-3.5 text-muted" /> {d.name}
          </button>
        ))}
      </div>
      {data?.path && (
        <div className="flex justify-end border-t border-border p-1.5">
          <Button size="sm" variant="secondary" onClick={() => onPick(data.path)}>Use this folder</Button>
        </div>
      )}
    </div>
  );
}

export function ImportDialog({ open, onOpenChange, initialTab = "local" }: { open: boolean; onOpenChange: (v: boolean) => void; initialTab?: string }) {
  const qc = useQueryClient();
  const navigate = useNavigate();
  const setRepo = useAppStore((s) => s.setRepo);
  const [tab, setTab] = useState(initialTab);
  const [path, setPath] = useState("");
  const [name, setName] = useState("");
  const [excludes, setExcludes] = useState("");
  const [url, setUrl] = useState("");
  const [token, setToken] = useState("");
  const [branch, setBranch] = useState<string | undefined>();
  const [branches, setBranches] = useState<string[]>([]);
  const [file, setFile] = useState<File | null>(null);

  const done = (repo: Repository) => {
    qc.invalidateQueries({ queryKey: ["repos"] });
    qc.invalidateQueries({ queryKey: ["dashboard"] });
    toast.success(`Importing ${repo.name}`, { description: "Indexing started in the background." });
    setRepo(repo.id);
    onOpenChange(false);
    navigate(`/repos/${repo.id}`);
  };

  const importMut = useMutation({
    mutationFn: async () => {
      const exclude_patterns = excludes.split("\n").map((s) => s.trim()).filter(Boolean);
      if (tab === "local") return api.post<Repository>("/api/repositories/import", { source_type: "local", path, name: name || undefined, exclude_patterns });
      if (tab === "github") return api.post<Repository>("/api/repositories/import", { source_type: "github", url, branch, token: token || undefined, name: name || undefined, exclude_patterns });
      if (tab === "sample") return api.post<Repository>("/api/repositories/import/sample");
      const form = new FormData();
      form.append("file", file!);
      if (name) form.append("name", name);
      return api.upload<Repository>("/api/repositories/import/zip", form);
    },
    onSuccess: done,
  });

  const branchMut = useMutation({
    mutationFn: () => api.post<{ branches: string[]; default: string | null }>("/api/repositories/github/branches", { url, token: token || undefined }),
    onSuccess: (d) => {
      setBranches(d.branches);
      setBranch(d.default ?? d.branches[0]);
    },
  });

  const canSubmit = tab === "local" ? !!path : tab === "github" ? !!url : tab === "zip" ? !!file : true;

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent title="Import repository" description="CodeSense never executes repository code or installs its dependencies." className="w-[min(94vw,620px)]">
        <Tabs value={tab} onValueChange={setTab}>
          <TabsList>
            <TabsTrigger value="local"><FolderGit2 /> Local folder</TabsTrigger>
            <TabsTrigger value="zip"><Package /> ZIP upload</TabsTrigger>
            <TabsTrigger value="github"><Github /> GitHub</TabsTrigger>
            <TabsTrigger value="sample"><Sparkles /> Demo</TabsTrigger>
          </TabsList>
          <TabsContent value="local" className="space-y-3">
            <p className="text-xs text-muted">Browsers can't grant direct filesystem access, so the CodeSense backend reads the folder on this machine. Restrict allowed locations with <code className="font-mono">CODESENSE_ALLOWED_LOCAL_ROOTS</code>.</p>
            <Field label="Folder path"><Input value={path} onChange={(e) => setPath(e.target.value)} placeholder="C:\\code\\my-project or /home/me/project" /></Field>
            <FolderBrowser onPick={setPath} />
          </TabsContent>
          <TabsContent value="zip" className="space-y-3">
            <label className="flex cursor-pointer flex-col items-center justify-center gap-2 rounded-md border border-dashed border-border px-4 py-8 text-center hover:bg-panel-2/50">
              <Upload className="h-5 w-5 text-muted" />
              <span className="text-[13px]">{file ? file.name : "Choose a .zip archive"}</span>
              <span className="text-[11px] text-muted">Extracted safely: path traversal, symlinks and zip bombs are rejected.</span>
              <input type="file" accept=".zip" className="hidden" onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
            </label>
          </TabsContent>
          <TabsContent value="github" className="space-y-3">
            <Field label="Repository URL"><Input value={url} onChange={(e) => setUrl(e.target.value)} placeholder="https://github.com/owner/repo" /></Field>
            <Field label="Personal access token (private repositories)" hint="Stored encrypted on this machine and only sent to github.com. Never written into git config.">
              <Input type="password" value={token} onChange={(e) => setToken(e.target.value)} placeholder="ghp_… (optional)" autoComplete="off" />
            </Field>
            <div className="flex items-end gap-2">
              <Field label="Branch" className="flex-1">
                {branches.length ? (
                  <Select value={branch} onValueChange={setBranch} options={branches.map((b) => ({ value: b, label: b }))} />
                ) : (
                  <Input value={branch ?? ""} onChange={(e) => setBranch(e.target.value || undefined)} placeholder="default branch" />
                )}
              </Field>
              <Button variant="secondary" disabled={!url || branchMut.isPending} onClick={() => branchMut.mutate()}>
                {branchMut.isPending ? <Spinner className="h-3.5 w-3.5" /> : null} Load branches
              </Button>
            </div>
            <ErrorNote error={branchMut.error} />
          </TabsContent>
          <TabsContent value="sample">
            <p className="text-[13px]">Import <span className="font-mono">samples/demo_shop</span>: a small multi-language shop (FastAPI backend, React frontend, Java and Go services) with known relationships. The built-in RAG evaluation dataset is written against it.</p>
          </TabsContent>
        </Tabs>
        {tab !== "sample" && (
          <div className="mt-3 grid gap-3 sm:grid-cols-2">
            <Field label="Display name"><Input value={name} onChange={(e) => setName(e.target.value)} placeholder="optional" /></Field>
            {tab !== "zip" && (
              <Field label="Extra exclude patterns" hint="gitignore syntax, one per line">
                <Textarea rows={2} value={excludes} onChange={(e) => setExcludes(e.target.value)} placeholder={"legacy/\n*.generated.ts"} className="font-mono text-xs" />
              </Field>
            )}
          </div>
        )}
        <ErrorNote error={importMut.error} className="mt-3" />
        <div className="mt-4 flex justify-end gap-2">
          <Button variant="ghost" onClick={() => onOpenChange(false)}>Cancel</Button>
          <Button disabled={!canSubmit || importMut.isPending} onClick={() => importMut.mutate()}>
            {importMut.isPending && <Spinner className="h-3.5 w-3.5 text-accent-foreground" />} Import & index
          </Button>
        </div>
      </DialogContent>
    </Dialog>
  );
}
