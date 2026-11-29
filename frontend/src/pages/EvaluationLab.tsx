import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { FlaskConical, Network, Play, Plus, Trash2 } from "lucide-react";
import { Fragment, useState } from "react";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/overlays";
import { Badge, Card, CardContent, CardHeader, CardTitle, Checkbox, ErrorNote, Field, Input, PageHeader, Spinner, Switch, Textarea } from "@/components/ui/primitives";
import { useModelSettings } from "@/hooks/queries";
import { useRepo } from "@/hooks/useRepo";
import { cn, pct, timeAgo } from "@/lib/utils";
import { api } from "@/services/api";

const MODES = ["vector", "keyword", "graph", "hybrid"] as const;
const MODE_LABEL: Record<string, string> = { vector: "Vector-only RAG", keyword: "Keyword-only (BM25)", graph: "Graph-only", hybrid: "Hybrid GraphRAG" };

function metric(v: number | null | undefined, kind: "pct" | "ms" | "num" = "pct") {
  if (v === null || v === undefined) return <span className="text-muted">—</span>;
  if (kind === "ms") return `${Math.round(v)} ms`;
  if (kind === "num") return v.toFixed(1);
  return pct(v, 0);
}

export default function EvaluationLab() {
  const repo = useRepo();
  const qc = useQueryClient();
  const { data: settings } = useModelSettings();
  const { data: qs } = useQuery({ queryKey: ["eval-questions", repo.id], queryFn: () => api.get<any>(`/api/repositories/${repo.id}/eval/questions`) });
  const { data: runs } = useQuery({ queryKey: ["eval-runs", repo.id], queryFn: () => api.get<any>(`/api/repositories/${repo.id}/eval/runs`).then((r) => r.items) });
  const [selected, setSelected] = useState<Set<string> | null>(null);
  const [modes, setModes] = useState<string[]>([...MODES]);
  const [k, setK] = useState("5");
  const [withAnswers, setWithAnswers] = useState(false);
  const [provider, setProvider] = useState("default");
  const [result, setResult] = useState<any>(null);
  const [expanded, setExpanded] = useState<string | null>(null);
  const [nq, setNq] = useState({ question: "", files: "", symbols: "", answer: "" });

  const questions: any[] = qs?.items ?? [];
  const chosen = selected ?? new Set(questions.map((q) => q.id));
  const run = useMutation({
    mutationFn: () => api.post<any>(`/api/repositories/${repo.id}/eval/run`, {
      question_ids: [...chosen], modes, k: Number(k), with_answers: withAnswers, provider: provider === "default" ? undefined : provider,
    }),
    onSuccess: (r) => { setResult(r); qc.invalidateQueries({ queryKey: ["eval-runs", repo.id] }); },
  });
  const graphMetrics = useMutation({ mutationFn: () => api.get<any>(`/api/repositories/${repo.id}/eval/graph-metrics`, { dataset: "demo_shop" }) });
  const add = useMutation({
    mutationFn: () => api.post(`/api/repositories/${repo.id}/eval/questions`, {
      question: nq.question, expected_files: nq.files.split("\n").map((s) => s.trim()).filter(Boolean),
      expected_symbols: nq.symbols.split(/[\n,]/).map((s) => s.trim()).filter(Boolean), reference_answer: nq.answer || undefined,
    }),
    onSuccess: () => { setNq({ question: "", files: "", symbols: "", answer: "" }); qc.invalidateQueries({ queryKey: ["eval-questions", repo.id] }); },
  });
  const del = useMutation({ mutationFn: (id: string) => api.del(`/api/repositories/${repo.id}/eval/questions/${id}`), onSuccess: () => qc.invalidateQueries({ queryKey: ["eval-questions", repo.id] }) });
  const loadRun = async (id: string) => {
    const r = await api.get<any>(`/api/repositories/${repo.id}/eval/runs/${id}`);
    setResult({ ...r.summary, results: r.results, modes: r.config.modes, with_answers: r.config.with_answers });
  };

  const summary = result?.summary ?? {};
  const K = result?.k ?? Number(k);
  const rows: [string, string, "pct" | "ms" | "num"][] = [
    [`recall@${K}`, "Recall@K", "pct"], [`precision@${K}`, "Precision@K", "pct"], ["mrr", "MRR", "pct"], [`ndcg@${K}`, "NDCG@K", "pct"],
    [`symbol_recall@${K}`, "Symbol recall@K", "pct"], ["relevant_chunks", "Relevant chunks", "num"], ["retrieved_chunks", "Retrieved chunks", "num"],
    ["graph_depth", "Graph depth", "num"], ["latency_ms", "Retrieval latency", "ms"],
    ["citation_accuracy", "Citation accuracy", "pct"], ["faithfulness", "Faithfulness (judge)", "pct"], ["answer_relevance", "Answer relevance (judge)", "pct"],
    ["context_relevance", "Context relevance (judge)", "pct"], ["unsupported_claim_rate", "Unsupported claim rate", "pct"],
  ];
  const best = (key: string, kind: string) => {
    const vals = (result?.modes ?? []).map((m: string) => summary[m]?.[key]).filter((v: any) => typeof v === "number");
    if (!vals.length) return null;
    return kind === "ms" || key === "unsupported_claim_rate" ? Math.min(...vals) : Math.max(...vals);
  };

  return (
    <div className="mx-auto max-w-7xl p-6">
      <PageHeader icon={FlaskConical} title="RAG evaluation lab" description="Measure whether graph retrieval actually improves code understanding. Every number below comes from a real run against this repository." />
      <div className="grid gap-4 lg:grid-cols-3">
        <Card className="lg:col-span-2">
          <CardHeader><CardTitle>Questions</CardTitle><span className="text-[11px] text-muted">{chosen.size} selected · built-in questions target samples/demo_shop</span></CardHeader>
          <CardContent className="max-h-80 space-y-1 overflow-auto">
            {questions.map((q) => (
              <div key={q.id} className="flex items-start gap-2 rounded px-2 py-1.5 hover:bg-panel-2">
                <Checkbox checked={chosen.has(q.id)} onCheckedChange={(v) => { const n = new Set(chosen); v ? n.add(q.id) : n.delete(q.id); setSelected(n); }} className="mt-0.5" />
                <div className="min-w-0 flex-1">
                  <div className="text-[13px]">{q.question}</div>
                  <div className="truncate font-mono text-[10.5px] text-muted">{q.expected_files.join(", ")}</div>
                </div>
                <Badge variant={q.builtin ? "outline" : "accent"}>{q.builtin ? q.dataset : "custom"}</Badge>
                {!q.builtin && <button onClick={() => del.mutate(q.id)} className="text-muted hover:text-danger" aria-label="Delete question"><Trash2 className="h-3.5 w-3.5" /></button>}
              </div>
            ))}
          </CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle>Run configuration</CardTitle></CardHeader>
          <CardContent className="space-y-3">
            <div className="space-y-1.5">
              {MODES.map((m) => (
                <label key={m} className="flex items-center gap-2 text-[13px]">
                  <Checkbox checked={modes.includes(m)} onCheckedChange={(v) => setModes(v ? [...modes, m] : modes.filter((x) => x !== m))} /> {MODE_LABEL[m]}
                </label>
              ))}
            </div>
            <Field label="K"><Select value={k} onValueChange={setK} options={["3", "5", "8", "10"].map((x) => ({ value: x, label: x }))} /></Field>
            <label className="flex items-center justify-between gap-2 text-[13px]">Generate & judge answers <Switch checked={withAnswers} onCheckedChange={setWithAnswers} /></label>
            {withAnswers && (
              <>
                <Select value={provider} onValueChange={setProvider} options={[{ value: "default", label: "Analysis default" }, ...Object.entries(settings?.ai.providers ?? {}).map(([n, c]) => ({ value: n, label: `${c.label} · ${c.model}` }))]} />
                <p className="text-[11px] text-muted">Answer metrics call the LLM for every question × mode (slow on local models). Judge scores are labelled with the judge model.</p>
              </>
            )}
            <Button className="w-full" disabled={run.isPending || !modes.length || !chosen.size} onClick={() => run.mutate()}>
              {run.isPending ? <Spinner className="h-3.5 w-3.5 text-accent-foreground" /> : <Play />} Run evaluation
            </Button>
            <ErrorNote error={run.error} />
          </CardContent>
        </Card>
      </div>

      {result && (
        <Card className="mt-4">
          <CardHeader>
            <CardTitle>Comparison</CardTitle>
            <span className="text-[11px] text-muted">{result.question_count ?? result.results?.length} questions · K={K}{result.llm ? ` · judge ${result.llm}` : ""}{result.llm_error ? ` · LLM unavailable: ${result.llm_error}` : ""}</span>
          </CardHeader>
          <CardContent className="overflow-x-auto">
            <table className="w-full text-[12.5px]">
              <thead><tr className="text-left text-muted"><th className="py-1.5 font-medium">Metric</th>{result.modes.map((m: string) => <th key={m} className="font-medium">{MODE_LABEL[m]}</th>)}</tr></thead>
              <tbody>
                {rows.map(([key, label, kind]) => {
                  const b = best(key, kind);
                  return (
                    <tr key={key} className="border-t border-border">
                      <td className="py-1.5 text-muted">{label}</td>
                      {result.modes.map((m: string) => {
                        const v = summary[m]?.[key];
                        return <td key={m} className={cn("tabular-nums", b !== null && v === b && result.modes.length > 1 && "font-semibold text-success")}>{metric(v, kind)}</td>;
                      })}
                    </tr>
                  );
                })}
              </tbody>
            </table>
            <div className="mt-4">
              <div className="mb-1 text-xs font-medium">Per question (file recall@{K})</div>
              <table className="w-full text-[12px]">
                <tbody>
                  {result.results.map((r: any) => (
                    <Fragment key={r.question_id}>
                      <tr className="cursor-pointer border-t border-border hover:bg-panel-2/50" onClick={() => setExpanded(expanded === r.question_id ? null : r.question_id)}>
                        <td className="py-1.5 pr-2">{r.question}</td>
                        {result.modes.map((m: string) => <td key={m} className="w-28 tabular-nums">{metric(r.modes[m]?.file_metrics?.recall)}</td>)}
                      </tr>
                      {expanded === r.question_id && (
                        <tr><td colSpan={1 + result.modes.length} className="bg-panel-2/30 px-2 py-2">
                          <div className="mb-1 text-[11px] text-muted">expected: {r.expected_files.join(", ")}</div>
                          <div className="grid gap-2 md:grid-cols-2">
                            {result.modes.map((m: string) => (
                              <div key={m} className="rounded border border-border p-2">
                                <div className="mb-1 text-[11px] font-medium">{MODE_LABEL[m]} · {r.modes[m].strategy} · {Math.round(r.modes[m].latency_ms)}ms</div>
                                {r.modes[m].retrieved_files.map((f: string) => <div key={f} className={cn("font-mono text-[11px]", r.expected_files.some((e: string) => f.endsWith(e) || e.endsWith(f)) ? "text-success" : "text-muted")}>{f}</div>)}
                                {r.modes[m].answer && <div className="mt-1 line-clamp-4 border-t border-border pt-1 text-[11px]">{r.modes[m].answer}</div>}
                                {r.modes[m].answer_error && <div className="text-[11px] text-danger">{r.modes[m].answer_error}</div>}
                              </div>
                            ))}
                          </div>
                        </td></tr>
                      )}
                    </Fragment>
                  ))}
                </tbody>
              </table>
            </div>
          </CardContent>
        </Card>
      )}

      <div className="mt-4 grid gap-4 lg:grid-cols-3">
        <Card>
          <CardHeader><CardTitle className="flex items-center gap-1.5"><Network className="h-3.5 w-3.5" /> Graph extraction metrics</CardTitle></CardHeader>
          <CardContent className="space-y-2 text-[13px]">
            <p className="text-[11px] text-muted">Compares extracted relationships with hand-verified ground truth (dataset: demo_shop). Only meaningful for the sample repository.</p>
            <Button size="sm" variant="secondary" onClick={() => graphMetrics.mutate()} disabled={graphMetrics.isPending}>{graphMetrics.isPending && <Spinner className="h-3 w-3" />} Compute</Button>
            <ErrorNote error={graphMetrics.error} />
            {graphMetrics.data && !graphMetrics.data.error && (
              <div className="space-y-1">
                {[["Relationship precision", "relationship_precision"], ["Relationship recall", "relationship_recall"], ["Function resolution accuracy", "function_resolution_accuracy"],
                  ["Dependency path accuracy", "dependency_path_accuracy"], ["Entity extraction accuracy", "entity_extraction_accuracy"]].map(([l, key]) => (
                  <div key={key} className="flex justify-between"><span className="text-muted">{l}</span><span className="tabular-nums">{metric(graphMetrics.data[key])}</span></div>
                ))}
                {graphMetrics.data.missing_edges.length > 0 && <div className="pt-1 text-[11px] text-warning">Missing: {graphMetrics.data.missing_edges.join("; ")}</div>}
                {graphMetrics.data.unexpected_edges.length > 0 && <div className="text-[11px] text-muted">Unexpected: {graphMetrics.data.unexpected_edges.join("; ")}</div>}
                <p className="text-[10.5px] text-muted">{graphMetrics.data.note}</p>
              </div>
            )}
            {graphMetrics.data?.error && <p className="text-xs text-warning">{graphMetrics.data.error}</p>}
          </CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle className="flex items-center gap-1.5"><Plus className="h-3.5 w-3.5" /> Add a custom question</CardTitle></CardHeader>
          <CardContent className="space-y-2">
            <Input value={nq.question} onChange={(e) => setNq({ ...nq, question: e.target.value })} placeholder="Question" />
            <Textarea rows={2} value={nq.files} onChange={(e) => setNq({ ...nq, files: e.target.value })} placeholder="Expected files, one per line" className="font-mono text-xs" />
            <Input value={nq.symbols} onChange={(e) => setNq({ ...nq, symbols: e.target.value })} placeholder="Expected symbols (comma separated)" />
            <Textarea rows={2} value={nq.answer} onChange={(e) => setNq({ ...nq, answer: e.target.value })} placeholder="Reference answer (optional)" />
            <Button size="sm" disabled={!nq.question.trim() || !nq.files.trim()} onClick={() => add.mutate()}>Add question</Button>
          </CardContent>
        </Card>
        <Card>
          <CardHeader><CardTitle>Previous runs</CardTitle></CardHeader>
          <CardContent className="space-y-1">
            {!runs?.length && <p className="text-xs text-muted">No runs yet.</p>}
            {runs?.map((r: any) => (
              <button key={r.id} onClick={() => loadRun(r.id)} className="flex w-full items-center justify-between rounded px-2 py-1 text-left text-[12px] hover:bg-panel-2">
                <span>{r.summary.question_count} q · {r.config.modes.join("/")}{r.config.with_answers ? " · answers" : ""}</span>
                <span className="text-[11px] text-muted">{timeAgo(r.created_at)}</span>
              </button>
            ))}
          </CardContent>
        </Card>
      </div>
    </div>
  );
}
