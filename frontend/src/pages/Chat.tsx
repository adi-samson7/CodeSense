import { useQuery, useQueryClient } from "@tanstack/react-query";
import { Bot, ChevronDown, ChevronRight, Copy, Eraser, MessageSquarePlus, Pencil, RotateCcw, Send, Square, Trash2, User } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { CitationList, useOpenCitation, ValidationBar } from "@/components/chat/Citations";
import { Markdown } from "@/components/chat/Markdown";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/overlays";
import { Badge, ErrorNote, Textarea, Tooltip } from "@/components/ui/primitives";
import { useModelSettings, useSessions } from "@/hooks/queries";
import { useRepo } from "@/hooks/useRepo";
import { cn, timeAgo } from "@/lib/utils";
import { api, streamSSE } from "@/services/api";
import { useChatStore } from "@/stores/app";
import type { ChatMessage, Citation } from "@/types";

const SUGGESTIONS = [
  "Explain the overall architecture of this project",
  "Where is authentication implemented?",
  "What happens when a user submits the login form?",
  "Which functions read or write the database?",
  "How does the frontend communicate with the backend?",
  "What are the riskiest, most depended-upon functions?",
];

interface LiveMessage extends Partial<ChatMessage> {
  role: "user" | "assistant";
  content: string;
  streaming?: boolean;
  error?: string;
}

function RetrievalDetails({ meta }: { meta: Record<string, any> }) {
  const [open, setOpen] = useState(false);
  if (!meta?.strategy) return null;
  const s = meta.strategy;
  return (
    <div className="mt-2 text-[11px] text-muted">
      <button onClick={() => setOpen(!open)} className="inline-flex items-center gap-1 hover:text-foreground">
        {open ? <ChevronDown className="h-3 w-3" /> : <ChevronRight className="h-3 w-3" />}
        Retrieval: <span className="text-foreground/80">{s.intent}</span> · {meta.mode} · {meta.timings_ms?.total ? `${Math.round(meta.timings_ms.total)} ms` : ""}
        {meta.provider && <> · {meta.provider}/{meta.model}</>}
      </button>
      {open && (
        <div className="mt-1.5 space-y-1 rounded-md border border-border bg-panel-2/40 p-2">
          <div>{s.rationale}</div>
          <div>Weights: {Object.entries(s.weights).map(([k, v]) => `${k} ${v}`).join(" · ")} · graph {s.graph_direction} depth {s.graph_depth} via {s.graph_edges.join(", ")}</div>
          {s.entities?.length > 0 && <div>Symbols in question: {s.entities.map((e: string) => <code key={e} className="mr-1 font-mono">{e}</code>)}</div>}
          {meta.seeds?.length > 0 && <div>Graph seeds: {meta.seeds.map((x: any) => `${x.name} (${x.reason})`).join("; ")}</div>}
          <div>Candidates: {Object.entries(meta.candidate_counts ?? {}).map(([k, v]) => `${k} ${v}`).join(" · ")}</div>
          <div>Timings: {Object.entries(meta.timings_ms ?? {}).map(([k, v]) => `${k} ${Math.round(Number(v))}ms`).join(" · ")}</div>
          {meta.retrieval_query && <div>Follow-up rewritten for retrieval as: “{meta.retrieval_query.replace(/\n/g, " ⏎ ")}”</div>}
          {meta.warnings?.map((w: string) => <div key={w} className="text-warning">{w}</div>)}
        </div>
      )}
    </div>
  );
}

export default function Chat() {
  const repo = useRepo();
  const qc = useQueryClient();
  const [params, setParams] = useSearchParams();
  const { activeSession, setActive } = useChatStore();
  const sessionId = params.get("session") ?? activeSession[repo.id] ?? null;
  const { data: sessions } = useSessions(repo.id);
  const { data: settings } = useModelSettings();
  const [input, setInput] = useState("");
  const [mode, setMode] = useState("hybrid");
  const [provider, setProvider] = useState<string>("default");
  const [model, setModel] = useState<string>("default");
  const [live, setLive] = useState<LiveMessage[] | null>(null);
  const [running, setRunning] = useState(false);
  const [editing, setEditing] = useState<{ id: string; text: string } | null>(null);
  const ctrl = useRef<AbortController | null>(null);
  const bottom = useRef<HTMLDivElement>(null);
  const openCitation = useOpenCitation(repo.id);

  const { data: session, error } = useQuery({
    queryKey: ["session", repo.id, sessionId],
    queryFn: () => api.get<{ messages: ChatMessage[]; title: string }>(`/api/repositories/${repo.id}/chat/sessions/${sessionId}`),
    enabled: !!sessionId,
    retry: false,
  });

  useEffect(() => {
    if (error) setActive(repo.id, null);
  }, [error, repo.id, setActive]);

  const messages: LiveMessage[] = live ?? session?.messages ?? [];
  useEffect(() => {
    bottom.current?.scrollIntoView({ block: "end" });
  }, [messages.length, live?.[live.length - 1]?.content]);

  const selectSession = (id: string | null) => {
    setActive(repo.id, id);
    setLive(null);
    setEditing(null);
    setParams(id ? { session: id } : {});
  };

  const providerOptions = useMemo(() => {
    const opts = [{ value: "default", label: `Default (${settings?.ai.active_provider ?? "ollama"})` }];
    for (const [name, cfg] of Object.entries(settings?.ai.providers ?? {})) {
      const usable = !cfg.is_cloud || (cfg.has_api_key && settings?.ai.cloud_consent[name]);
      if (usable) opts.push({ value: name, label: `${cfg.label} · ${cfg.model}` });
    }
    return opts;
  }, [settings]);

  // Live model list from the effective provider (fetched with the saved key; nothing hard-coded).
  const effectiveProvider = provider === "default" ? settings?.ai.active_provider ?? "ollama" : provider;
  const effectiveCfg = settings?.ai.providers[effectiveProvider];
  const { data: modelList, isFetching: modelsLoading, refetch: refetchModels } = useQuery({
    queryKey: ["provider-models", effectiveProvider],
    queryFn: () => api.get<{ ok: boolean; models: string[]; error?: string }>(`/api/settings/providers/${effectiveProvider}/models`),
    enabled: !!settings && (!effectiveCfg?.is_cloud || !!effectiveCfg?.has_api_key),
    staleTime: 5 * 60_000,
    refetchOnWindowFocus: false,
  });
  useEffect(() => { setModel("default"); }, [effectiveProvider]);
  const modelOptions = useMemo(() => {
    const opts = [{ value: "default", label: `Model: ${effectiveCfg?.model ?? "default"}` }];
    for (const m of modelList?.models ?? []) if (m !== effectiveCfg?.model) opts.push({ value: m, label: m });
    return opts;
  }, [modelList, effectiveCfg?.model]);

  async function run(body: Record<string, unknown>, baseline: LiveMessage[]) {
    setRunning(true);
    const ac = new AbortController();
    ctrl.current = ac;
    let sid = sessionId;
    const update = (fn: (m: LiveMessage) => LiveMessage) => setLive((cur) => {
      if (!cur) return cur;
      const copy = [...cur];
      copy[copy.length - 1] = fn(copy[copy.length - 1]);
      return copy;
    });
    setLive([...baseline, { role: "assistant", content: "", streaming: true, meta: {} }]);
    try {
      await streamSSE(`/api/repositories/${repo.id}/chat`, {
        body: { ...body, mode, provider: provider === "default" ? undefined : provider, model: model === "default" ? undefined : model },
        signal: ac.signal,
        onEvent: (e) => {
          if (e.event === "session") {
            sid = e.data.session_id;
            setActive(repo.id, sid);
            // give the just-sent prompt its saved id so it can be edited even if the answer fails
            setLive((cur) => cur?.map((m, i) => (i === cur.length - 2 && m.role === "user" ? { ...m, id: e.data.user_message_id } : m)) ?? cur);
          } else if (e.event === "meta") update((m) => ({ ...m, meta: e.data }));
          else if (e.event === "token") update((m) => ({ ...m, content: m.content + e.data.text }));
          else if (e.event === "error") update((m) => ({ ...m, streaming: false, error: e.data.message }));
          else if (e.event === "done") update((m) => ({ ...m, streaming: false, content: e.data.answer, citations: e.data.citations, meta: { ...m.meta, validation: e.data.validation } }));
        },
      });
    } catch (err) {
      update((m) => ({ ...m, streaming: false, error: (err as Error).message }));
    } finally {
      setRunning(false);
      if (sid) {
        if (sid !== params.get("session")) setParams({ session: sid });
        qc.invalidateQueries({ queryKey: ["sessions", repo.id] });
        try {
          // swap the live transcript for the persisted one only once it has been reloaded
          await qc.fetchQuery({
            queryKey: ["session", repo.id, sid],
            queryFn: () => api.get<{ messages: ChatMessage[]; title: string }>(`/api/repositories/${repo.id}/chat/sessions/${sid}`),
            staleTime: 0,
          });
          setLive((cur) => (cur?.some((m) => m.error) ? cur : null));
        } catch {
          /* keep showing the streamed transcript */
        }
      }
    }
  }

  const send = (text?: string) => {
    const q = (text ?? input).trim();
    if (!q || running) return;
    setInput("");
    run({ session_id: sessionId ?? undefined, message: q }, [...(session?.messages ?? []), { role: "user", content: q }]);
  };

  const resend = (index: number) => {
    const q = editing?.text.trim();
    if (!editing || !q || !sessionId || running) return;
    setEditing(null);
    run({ session_id: sessionId, message: q, edit_message_id: editing.id }, [...messages.slice(0, index), { role: "user", content: q }]);
  };

  const regenerate = () => {
    if (!sessionId || running) return;
    const base = [...(session?.messages ?? [])];
    while (base.length && base[base.length - 1].role === "assistant") base.pop();
    run({ session_id: sessionId, regenerate: true }, base);
  };

  const clear = async () => {
    if (!sessionId) return;
    await api.del(`/api/repositories/${repo.id}/chat/sessions/${sessionId}/messages`);
    setLive(null);
    qc.invalidateQueries({ queryKey: ["session", repo.id, sessionId] });
  };

  const remove = async (id: string) => {
    await api.del(`/api/repositories/${repo.id}/chat/sessions/${id}`);
    if (id === sessionId) selectSession(null);
    qc.invalidateQueries({ queryKey: ["sessions", repo.id] });
  };

  return (
    <div className="flex h-full min-h-0">
      <aside className="flex w-60 shrink-0 flex-col border-r border-border">
        <div className="p-2"><Button className="w-full" variant="secondary" onClick={() => selectSession(null)}><MessageSquarePlus /> New conversation</Button></div>
        <div className="flex-1 space-y-px overflow-auto px-2 pb-2">
          {(sessions ?? []).map((s) => (
            <div key={s.id} className={cn("group flex items-center gap-1 rounded-md px-2 py-1.5 hover:bg-panel-2", s.id === sessionId && "bg-panel-2")}>
              <button onClick={() => selectSession(s.id)} className="min-w-0 flex-1 text-left">
                <div className="truncate text-[12.5px]">{s.title}</div>
                <div className="text-[10.5px] text-muted">{timeAgo(s.updated_at)}</div>
              </button>
              <button onClick={() => remove(s.id)} className="hidden rounded p-1 text-muted hover:text-danger group-hover:block" aria-label="Delete conversation"><Trash2 className="h-3 w-3" /></button>
            </div>
          ))}
        </div>
      </aside>

      <section className="flex min-w-0 flex-1 flex-col">
        <div className="min-h-0 flex-1 overflow-auto">
          <div className="mx-auto max-w-3xl px-5 py-6">
            {messages.length === 0 && (
              <div className="pt-10 text-center">
                <Bot className="mx-auto h-7 w-7 text-accent" />
                <h2 className="mt-3 text-base font-semibold">Ask anything about {repo.name}</h2>
                <p className="mx-auto mt-1 max-w-md text-xs text-muted">Answers combine semantic search, keyword search and the code knowledge graph. Every claim is cited and citations are verified against what was retrieved.</p>
                <div className="mt-6 grid gap-2 sm:grid-cols-2">
                  {SUGGESTIONS.map((s) => (
                    <button key={s} onClick={() => send(s)} className="rounded-md border border-border bg-panel px-3 py-2 text-left text-[12.5px] text-foreground/85 hover:border-accent/40">{s}</button>
                  ))}
                </div>
              </div>
            )}
            {messages.map((m, i) => {
              const isLast = i === messages.length - 1;
              const meta = m.meta ?? {};
              const pool: Citation[] = [...(meta.sources ?? []).map((s: any) => ({ ...s, kind: "source" })), ...(meta.facts ?? []).map((f: any) => ({ ...f, kind: "graph_fact" })), ...(m.citations ?? [])];
              const byMarker = new Map(pool.map((c) => [c.marker, c]));
              const valid = m.streaming ? undefined : new Set((m.citations ?? []).map((c) => c.marker));
              return (
                <div key={m.id ?? i} className="mb-6 flex gap-3">
                  <div className={cn("mt-0.5 flex h-6 w-6 shrink-0 items-center justify-center rounded-md", m.role === "user" ? "bg-panel-2" : "bg-accent/15")}>
                    {m.role === "user" ? <User className="h-3.5 w-3.5" /> : <Bot className="h-3.5 w-3.5 text-accent" />}
                  </div>
                  <div className="min-w-0 flex-1">
                    {m.role === "user" ? (
                      editing && editing.id === m.id ? (
                        <div className="space-y-2">
                          <Textarea
                            autoFocus
                            rows={3}
                            maxLength={8000}
                            value={editing.text}
                            onChange={(e) => setEditing({ id: editing.id, text: e.target.value })}
                            onKeyDown={(e) => {
                              if (e.key === "Escape") setEditing(null);
                              if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); resend(i); }
                            }}
                            aria-label="Edit message"
                          />
                          <div className="flex items-center gap-2">
                            <Button size="sm" onClick={() => resend(i)} disabled={!editing.text.trim() || running}><Send /> Resend</Button>
                            <Button size="sm" variant="ghost" onClick={() => setEditing(null)}>Cancel</Button>
                            {i < messages.length - 2 && <span className="text-[11px] text-warning">Later messages in this conversation will be replaced.</span>}
                          </div>
                        </div>
                      ) : (
                        <div className="flex items-start gap-2">
                          <div className="min-w-0 flex-1 whitespace-pre-wrap pt-0.5 text-[13.5px]">{m.content}</div>
                          {m.id && !running && (
                            <Tooltip content="Edit & resend"><Button size="icon-sm" variant="ghost" aria-label="Edit & resend" onClick={() => setEditing({ id: m.id!, text: m.content })}><Pencil /></Button></Tooltip>
                          )}
                        </div>
                      )
                    ) : (
                      <>
                        {m.content ? (
                          <Markdown text={m.content} streaming={m.streaming} onCite={(mk) => openCitation(byMarker.get(mk))} validMarkers={valid}
                            suspect={new Map((meta.validation?.mismatched_citations ?? []).map((x: any) => [x.marker, x.reason]))} />
                        ) : m.streaming ? (
                          <div className="cs-caret pt-0.5 text-xs text-muted">{meta.strategy ? `Retrieved ${meta.sources?.length ?? 0} sources and ${meta.facts?.length ?? 0} graph facts — generating` : "Retrieving context"}</div>
                        ) : null}
                        <ErrorNote error={m.error} className="mt-2" />
                        {!m.streaming && <ValidationBar v={meta.validation} />}
                        {!m.streaming && <CitationList citations={m.citations ?? []} onOpen={openCitation} />}
                        <RetrievalDetails meta={meta} />
                        {!m.streaming && m.content && (
                          <div className="mt-2 flex gap-1">
                            <Tooltip content="Copy answer"><Button size="icon-sm" variant="ghost" onClick={() => { navigator.clipboard.writeText(m.content); toast.success("Copied"); }}><Copy /></Button></Tooltip>
                            {isLast && sessionId && <Tooltip content="Regenerate"><Button size="icon-sm" variant="ghost" onClick={regenerate}><RotateCcw /></Button></Tooltip>}
                          </div>
                        )}
                      </>
                    )}
                  </div>
                </div>
              );
            })}
            <div ref={bottom} />
          </div>
        </div>

        <div className="border-t border-border bg-panel/50 px-5 py-3">
          <div className="mx-auto max-w-3xl">
            <div className="rounded-lg border border-border bg-panel focus-within:ring-2 focus-within:ring-ring/30">
              <Textarea
                rows={2}
                value={input}
                onChange={(e) => setInput(e.target.value)}
                onKeyDown={(e) => { if (e.key === "Enter" && !e.shiftKey) { e.preventDefault(); send(); } }}
                placeholder="Ask about architecture, a function, a flow, a bug…  (Enter to send, Shift+Enter for newline)"
                className="resize-none border-0 bg-transparent focus:ring-0"
                aria-label="Chat message"
              />
              <div className="flex items-center gap-2 px-2 pb-2">
                <Select value={mode} onValueChange={setMode} className="h-7 w-36 text-xs"
                  options={[{ value: "hybrid", label: "Hybrid GraphRAG" }, { value: "vector", label: "Vector only" }, { value: "keyword", label: "Keyword only" }, { value: "graph", label: "Graph only" }]} />
                <Select value={provider} onValueChange={setProvider} className="h-7 w-56 text-xs" options={providerOptions} />
                <Select value={model} onValueChange={setModel} className="h-7 w-52 text-xs" options={modelOptions} />
                <Tooltip content={modelList?.ok === false ? `Could not load models: ${modelList.error}` : "Reload available models"}>
                  <Button size="icon-sm" variant="ghost" onClick={() => refetchModels()} disabled={modelsLoading} aria-label="Reload models"><RotateCcw className={modelsLoading ? "animate-spin" : ""} /></Button>
                </Tooltip>
                {provider !== "default" && settings?.ai.providers[provider]?.is_cloud && <Badge variant="warning">sends snippets to {provider}</Badge>}
                <div className="ml-auto flex gap-1">
                  {sessionId && <Tooltip content="Clear conversation"><Button size="icon-sm" variant="ghost" onClick={clear} disabled={running}><Eraser /></Button></Tooltip>}
                  {running ? (
                    <Button size="sm" variant="secondary" onClick={() => ctrl.current?.abort()}><Square /> Stop</Button>
                  ) : (
                    <Button size="sm" onClick={() => send()} disabled={!input.trim()}><Send /> Send</Button>
                  )}
                </div>
              </div>
            </div>
          </div>
        </div>
      </section>
    </div>
  );
}
