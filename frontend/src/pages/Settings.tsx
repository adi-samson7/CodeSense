import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Cloud, Cpu, HardDrive, KeyRound, Lock, PlugZap, Settings2, ShieldAlert, SlidersHorizontal, Trash2 } from "lucide-react";
import { useEffect, useState } from "react";
import { NavLink, useParams } from "react-router-dom";
import { toast } from "sonner";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/overlays";
import { Badge, Card, CardContent, CardDescription, CardHeader, CardTitle, Checkbox, ErrorNote, Field, Input, PageHeader, Skeleton, Spinner, Switch, Textarea } from "@/components/ui/primitives";
import { useModelSettings, useSaveModelSettings } from "@/hooks/queries";
import { cn, formatBytes, formatNumber } from "@/lib/utils";
import { api } from "@/services/api";
import { useAppStore } from "@/stores/app";
import type { ProviderConfig } from "@/types";

const TABS = [
  { id: "models", label: "AI Models", icon: Cpu },
  { id: "indexing", label: "Indexing", icon: SlidersHorizontal },
  { id: "storage", label: "Storage", icon: HardDrive },
  { id: "general", label: "General", icon: Settings2 },
];

const PROVIDER_HELP: Record<string, { keyLabel: string; keyPlaceholder: string; link: string; models: string; baseHint?: string }> = {
  ollama: { keyLabel: "", keyPlaceholder: "", link: "https://ollama.com/library", models: "Pull a model with `ollama pull qwen2.5:3b`." },
  gemini: { keyLabel: "Gemini API key", keyPlaceholder: "AIza…", link: "https://aistudio.google.com/apikey", models: "e.g. gemini-3.8-flash — use “Load models” to list what your key can access." },
  openai: { keyLabel: "API key", keyPlaceholder: "sk-…", link: "https://platform.openai.com/api-keys", models: "Any model id served by the endpoint.", baseHint: "Works with OpenAI, OpenRouter, Groq, Together, Mistral, LM Studio, vLLM… (OpenAI-compatible /chat/completions)." },
  anthropic: { keyLabel: "Anthropic API key", keyPlaceholder: "sk-ant-…", link: "https://console.anthropic.com/settings/keys", models: "e.g. claude-sonnet-5-5 — use “Load models” to list available models." },
};

function ProviderCard({ name, cfg, active, consent, onActivate }: { name: string; cfg: ProviderConfig; active: boolean; consent: boolean; onActivate: () => void }) {
  const save = useSaveModelSettings();
  const help = PROVIDER_HELP[name];
  const [model, setModel] = useState(cfg.model);
  const [baseUrl, setBaseUrl] = useState(cfg.base_url ?? "");
  const [key, setKey] = useState("");
  const [models, setModels] = useState<string[]>([]);
  const [agree, setAgree] = useState(consent);
  useEffect(() => { setModel(cfg.model); setBaseUrl(cfg.base_url ?? ""); }, [cfg.model, cfg.base_url]);
  useEffect(() => {
    setAgree(consent);
  }, [consent]);

  const test = useMutation({
    mutationFn: () => api.post<any>(`/api/settings/providers/${name}/test`, { model, base_url: baseUrl || undefined, api_key: key || undefined }),
    onSuccess: (r) => {
      if (r.ok) {
        setModels(r.models ?? []);
        toast.success(`${cfg.label}: connected`, { description: r.model_available === false ? `Model “${model}” was not found in the list` : `${r.models?.length ?? 0} models available` });
      } else toast.error(`${cfg.label}: ${r.error}`);
    },
  });

  const persist = (extra: Record<string, unknown> = {}) =>
    save.mutateAsync({ providers: { [name]: { model, base_url: baseUrl || undefined, ...(key ? { api_key: key } : {}) } }, ...(cfg.is_cloud ? { cloud_consent: { [name]: agree } } : {}), ...extra })
      .then(() => { setKey(""); toast.success(`${cfg.label} settings saved`); })
      .catch((e) => toast.error((e as Error).message));

  return (
    <Card className={cn(active && "border-accent/50 ring-1 ring-accent/30")}>
      <CardHeader>
        <div>
          <CardTitle className="flex items-center gap-2">
            {cfg.is_cloud ? <Cloud className="h-3.5 w-3.5 text-muted" /> : <Lock className="h-3.5 w-3.5 text-success" />} {cfg.label}
            {active && <Badge variant="accent">active</Badge>}
            {cfg.is_cloud ? (cfg.has_api_key ? <Badge variant="success"><KeyRound className="h-3 w-3" /> {cfg.api_key_masked}</Badge> : <Badge variant="outline">no key</Badge>) : <Badge variant="success">runs locally</Badge>}
          </CardTitle>
          <CardDescription className="mt-1">{cfg.is_cloud ? "Optional. Uses your own API key; retrieved code context is sent to this provider when it answers." : "Default. Everything stays on this machine."}</CardDescription>
        </div>
        {!active && <Button size="sm" variant="secondary" disabled={cfg.is_cloud && (!cfg.has_api_key || !consent)} onClick={onActivate} title={cfg.is_cloud && (!cfg.has_api_key || !consent) ? "Save a key and consent first" : undefined}>Use for chat</Button>}
      </CardHeader>
      <CardContent className="space-y-3">
        <div className="grid gap-3 md:grid-cols-2">
          <Field label="Model" hint={help.models}>
            {models.length ? <Select value={model} onValueChange={setModel} options={models.map((m) => ({ value: m, label: m }))} /> : <Input value={model} onChange={(e) => setModel(e.target.value)} />}
          </Field>
          <Field label={name === "ollama" ? "Ollama URL" : "API base URL"} hint={help.baseHint}>
            <Input value={baseUrl} onChange={(e) => setBaseUrl(e.target.value)} className="font-mono text-xs" />
          </Field>
        </div>
        {cfg.is_cloud && (
          <Field label={help.keyLabel} hint={<>Stored encrypted (Fernet) in the local database and never returned to the browser. <a className="text-accent" href={help.link} target="_blank" rel="noreferrer">Get a key</a></>}>
            <div className="flex gap-2">
              <Input type="password" autoComplete="off" value={key} onChange={(e) => setKey(e.target.value)} placeholder={cfg.has_api_key ? `Saved (${cfg.api_key_masked}) — type to replace` : help.keyPlaceholder} className="font-mono text-xs" />
              {cfg.has_api_key && (
                <Button variant="danger" size="icon" aria-label="Remove key" onClick={() => save.mutateAsync({ providers: { [name]: { api_key: "" } }, cloud_consent: { [name]: false } }).then(() => toast.success("Key removed"))}><Trash2 /></Button>
              )}
            </div>
          </Field>
        )}
        {cfg.is_cloud && (
          <label className="flex items-start gap-2 rounded-md border border-warning/30 bg-warning/5 p-2.5 text-xs">
            <Checkbox checked={agree} onCheckedChange={(v) => setAgree(!!v)} className="mt-0.5" />
            <span><ShieldAlert className="mr-1 inline h-3.5 w-3.5 text-warning" />I understand that when {cfg.label} is used, the question plus retrieved code excerpts and graph facts are sent to {cfg.label}. Secret files (.env, keys) are never indexed and credential-looking values are redacted, but proprietary source code will leave this machine.</span>
          </label>
        )}
        <div className="flex flex-wrap gap-2">
          <Button size="sm" variant="secondary" onClick={() => test.mutate()} disabled={test.isPending}>{test.isPending ? <Spinner className="h-3 w-3" /> : <PlugZap />} {name === "ollama" ? "Test & load models" : "Test key & load models"}</Button>
          <Button size="sm" onClick={() => persist()} disabled={save.isPending}>Save</Button>
        </div>
        {test.data && !test.data.ok && <ErrorNote error={test.data.error} />}
        {test.data?.ok && <p className="flex items-center gap-1 text-[11px] text-success"><CheckCircle2 className="h-3 w-3" /> Connection OK — only the models list was requested; no code was sent.</p>}
      </CardContent>
    </Card>
  );
}

function ModelsTab() {
  const { data, isLoading } = useModelSettings();
  const save = useSaveModelSettings();
  const [embed, setEmbed] = useState("");
  const [rerank, setRerank] = useState("");
  useEffect(() => { if (data) { setEmbed(data.models.embedding_model); setRerank(data.models.reranker_model); } }, [data]);
  if (isLoading || !data) return <Skeleton className="h-96" />;
  const ai = data.ai;
  const order = ["ollama", "gemini", "openai", "anthropic"];
  const usable = order.filter((n) => !ai.providers[n].is_cloud || (ai.providers[n].has_api_key && ai.cloud_consent[n]));
  const activate = (name: string) => save.mutateAsync({ active_provider: name }).then(() => toast.success(`${ai.providers[name].label} is now the chat provider`)).catch((e) => toast.error((e as Error).message));

  return (
    <div className="space-y-4">
      <Card>
        <CardHeader><div><CardTitle>Provider routing</CardTitle><CardDescription className="mt-1">Local models are the default. Add your own API key below to use a hosted model for chat or for heavier analysis.</CardDescription></div></CardHeader>
        <CardContent className="grid gap-3 md:grid-cols-4">
          <Field label="Chat provider">
            <Select value={ai.active_provider} onValueChange={activate} options={usable.map((n) => ({ value: n, label: ai.providers[n].label }))} />
          </Field>
          <Field label="Analysis provider" hint="Impact, flow, bug and docs narratives">
            <Select value={ai.analysis_provider ?? "same"} onValueChange={(v) => save.mutate({ analysis_provider: v === "same" ? "" : v })}
              options={[{ value: "same", label: "Same as chat" }, ...usable.map((n) => ({ value: n, label: ai.providers[n].label }))]} />
          </Field>
          <Field label="Temperature"><Input type="number" step="0.1" min={0} max={2} defaultValue={ai.temperature} onBlur={(e) => save.mutate({ temperature: Number(e.target.value) })} /></Field>
          <Field label="Max output tokens"><Input type="number" min={64} max={32000} defaultValue={ai.max_output_tokens} onBlur={(e) => save.mutate({ max_output_tokens: Number(e.target.value) })} /></Field>
        </CardContent>
      </Card>
      <div className="grid gap-4 xl:grid-cols-2">
        {order.map((n) => <ProviderCard key={n} name={n} cfg={ai.providers[n]} active={ai.active_provider === n} consent={!!ai.cloud_consent[n]} onActivate={() => activate(n)} />)}
      </div>
      <Card>
        <CardHeader><div><CardTitle>Retrieval models (always local)</CardTitle><CardDescription className="mt-1">Sentence-Transformers models downloaded once from Hugging Face and run on this machine. Changing the embedding model re-embeds repositories on their next index.</CardDescription></div></CardHeader>
        <CardContent className="grid gap-3 md:grid-cols-[1fr_1fr_auto]">
          <Field label="Embedding model" hint={data.embedding_loaded ? "loaded" : "loads on first use"}><Input value={embed} onChange={(e) => setEmbed(e.target.value)} className="font-mono text-xs" /></Field>
          <Field label="Reranker (cross-encoder)" hint={data.reranker_loaded ? "loaded" : "loads on first use"}><Input value={rerank} onChange={(e) => setRerank(e.target.value)} className="font-mono text-xs" /></Field>
          <div className="flex items-end gap-3 pb-1">
            <label className="flex items-center gap-2 text-xs">Rerank <Switch checked={data.models.reranker_enabled} onCheckedChange={(v) => save.mutate({ reranker_enabled: v })} /></label>
            <Button size="sm" onClick={() => save.mutateAsync({ embedding_model: embed, reranker_model: rerank }).then(() => toast.success("Saved"))}>Save</Button>
          </div>
        </CardContent>
      </Card>
    </div>
  );
}

function IndexingTab() {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["settings", "indexing"], queryFn: () => api.get<any>("/api/settings/indexing") });
  const { data: retrieval } = useQuery({ queryKey: ["settings", "retrieval"], queryFn: () => api.get<any>("/api/settings/retrieval") });
  const [form, setForm] = useState<any>(null);
  const [rform, setRform] = useState<any>(null);
  useEffect(() => { if (data) setForm({ ...data, global_excludes: (data.global_excludes ?? []).join("\n") }); }, [data]);
  useEffect(() => { if (retrieval) setRform(retrieval); }, [retrieval]);
  const save = useMutation({
    mutationFn: async () => {
      await api.put("/api/settings/indexing", { ...form, global_excludes: form.global_excludes.split("\n").map((s: string) => s.trim()).filter(Boolean) });
      await api.put("/api/settings/retrieval", rform);
    },
    onSuccess: () => { toast.success("Saved"); qc.invalidateQueries({ queryKey: ["settings"] }); },
    onError: (e) => toast.error((e as Error).message),
  });
  if (!form || !rform) return <Skeleton className="h-64" />;
  const num = (obj: any, set: any, k: string) => ({ value: obj[k], onChange: (e: any) => set({ ...obj, [k]: Number(e.target.value) }), type: "number" });
  return (
    <div className="space-y-4">
      <Card>
        <CardHeader><CardTitle>Indexing</CardTitle></CardHeader>
        <CardContent className="grid gap-3 md:grid-cols-3">
          <Field label="Max file size (KB)" hint="Larger files are skipped"><Input {...num(form, setForm, "max_file_size_kb")} /></Field>
          <Field label="Max chunk lines" hint="Oversized symbols are split with overlap"><Input {...num(form, setForm, "chunk_max_lines")} /></Field>
          <Field label="Embedding batch size"><Input {...num(form, setForm, "embedding_batch_size")} /></Field>
          <label className="flex items-center gap-2 text-[13px]"><Switch checked={form.respect_gitignore} onCheckedChange={(v) => setForm({ ...form, respect_gitignore: v })} /> Respect .gitignore</label>
          <Field label="Global exclude patterns" className="md:col-span-3" hint="gitignore syntax, applied to every repository in addition to built-in rules (node_modules, build, venv, secrets, binaries…)">
            <Textarea rows={4} value={form.global_excludes} onChange={(e) => setForm({ ...form, global_excludes: e.target.value })} className="font-mono text-xs" />
          </Field>
        </CardContent>
      </Card>
      <Card>
        <CardHeader><CardTitle>Retrieval</CardTitle></CardHeader>
        <CardContent className="grid gap-3 md:grid-cols-4">
          <Field label="Top K chunks in context"><Input {...num(rform, setRform, "top_k")} /></Field>
          <Field label="Candidates per retriever"><Input {...num(rform, setRform, "candidates")} /></Field>
          <Field label="Max graph hops"><Input {...num(rform, setRform, "graph_hops")} /></Field>
          <Field label="RRF k" hint="Reciprocal Rank Fusion constant"><Input {...num(rform, setRform, "rrf_k")} /></Field>
        </CardContent>
      </Card>
      <Button onClick={() => save.mutate()} disabled={save.isPending}>Save</Button>
    </div>
  );
}

function StorageTab() {
  const qc = useQueryClient();
  const { data } = useQuery({ queryKey: ["settings", "storage"], queryFn: () => api.get<any>("/api/settings/storage") });
  const prune = useMutation({ mutationFn: () => api.post<any>("/api/settings/storage/prune"), onSuccess: (r) => { toast.success(`Removed ${r.removed_directories.length} folders, ${r.removed_collections.length} collections`); qc.invalidateQueries({ queryKey: ["settings", "storage"] }); } });
  if (!data) return <Skeleton className="h-64" />;
  return (
    <div className="grid gap-4 md:grid-cols-2">
      <Card>
        <CardHeader><CardTitle>Data directory</CardTitle></CardHeader>
        <CardContent className="space-y-1.5 text-[13px]">
          <div className="font-mono text-xs text-muted">{data.data_dir}</div>
          {Object.entries(data.sizes).map(([k, v]) => <div key={k} className="flex justify-between"><span className="capitalize text-muted">{k}</span><span className="tabular-nums">{formatBytes(v as number)}</span></div>)}
          <div className="flex justify-between border-t border-border pt-1.5"><span className="text-muted">Graph backend</span><Badge variant="outline">{data.graph_backend}</Badge></div>
          <div className="flex justify-between"><span className="text-muted">Vector store</span><Badge variant="outline">Qdrant {data.vector_mode}</Badge></div>
        </CardContent>
      </Card>
      <Card>
        <CardHeader><CardTitle>Records</CardTitle></CardHeader>
        <CardContent className="space-y-1.5 text-[13px]">
          {Object.entries(data.counts).map(([k, v]) => <div key={k} className="flex justify-between"><span className="capitalize text-muted">{k.replace(/_/g, " ")}</span><span className="tabular-nums">{formatNumber(v as number)}</span></div>)}
          <Button size="sm" variant="secondary" className="mt-2" onClick={() => prune.mutate()} disabled={prune.isPending}>Remove orphaned data</Button>
        </CardContent>
      </Card>
    </div>
  );
}

function GeneralTab() {
  const { theme, setTheme } = useAppStore();
  return (
    <Card>
      <CardHeader><CardTitle>Appearance</CardTitle></CardHeader>
      <CardContent className="flex items-center justify-between text-[13px]">
        <span>Dark theme</span>
        <Switch checked={theme === "dark"} onCheckedChange={(v) => { setTheme(v ? "dark" : "light"); api.put("/api/settings/general", { theme: v ? "dark" : "light" }).catch(() => {}); }} />
      </CardContent>
    </Card>
  );
}

export default function Settings() {
  const { tab = "models" } = useParams();
  return (
    <div className="mx-auto max-w-6xl p-6">
      <PageHeader title="Settings" />
      <div className="mb-5 flex gap-1 border-b border-border">
        {TABS.map((t) => (
          <NavLink key={t.id} to={`/settings/${t.id}`} className={({ isActive }) => cn("flex items-center gap-1.5 border-b-2 px-3 pb-2 text-[13px] text-muted hover:text-foreground", isActive ? "border-accent text-foreground" : "border-transparent")}>
            <t.icon className="h-3.5 w-3.5" /> {t.label}
          </NavLink>
        ))}
      </div>
      {tab === "models" && <ModelsTab />}
      {tab === "indexing" && <IndexingTab />}
      {tab === "storage" && <StorageTab />}
      {tab === "general" && <GeneralTab />}
    </div>
  );
}
