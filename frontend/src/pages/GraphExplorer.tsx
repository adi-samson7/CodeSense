import { ArrowDownToLine, ArrowLeftRight, Download, Expand, FileCode2, Maximize2, Minimize2, Route, Shrink, Waypoints, X, Zap, ZoomIn, ZoomOut } from "lucide-react";
import { useEffect, useMemo, useRef, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { toast } from "sonner";
import { CodeGraph, type CodeGraphHandle, GraphLegend, type LayoutName } from "@/components/graph/CodeGraph";
import { EDGE_STYLE, KIND_STYLE } from "@/components/graph/graphStyle";
import { SymbolPicker, type PickedNode } from "@/components/repository/SymbolPicker";
import { Button } from "@/components/ui/button";
import { Select } from "@/components/ui/overlays";
import { Badge, Spinner, Switch, Tooltip } from "@/components/ui/primitives";
import { useGraph } from "@/hooks/queries";
import { useRepo } from "@/hooks/useRepo";
import { cn } from "@/lib/utils";
import { api } from "@/services/api";
import type { GraphEdge, GraphNode, SubGraph } from "@/types";

const VIEWS = [
  { value: "overview", label: "Repository overview" },
  { value: "files", label: "File dependencies" },
  { value: "calls", label: "Function call graph" },
  { value: "classes", label: "Class inheritance" },
  { value: "modules", label: "Module relationships" },
  { value: "api", label: "API dependencies" },
  { value: "custom", label: "Custom exploration" },
];
const ALL_KINDS = ["File", "Module", "Function", "Method", "Class", "Interface", "ApiEndpoint", "DatabaseModel", "DatabaseTable", "Test", "ExternalDependency", "Variable", "Package", "Import"];
const ALL_EDGES = ["CALLS", "IMPORTS", "DEPENDS_ON", "HANDLES", "REFERENCES", "EXTENDS", "IMPLEMENTS", "READS_FROM", "WRITES_TO", "TESTS", "USES", "EXPOSES", "DEFINES", "EXPORTS"];

function download(name: string, href: string) {
  const a = document.createElement("a");
  a.href = href;
  a.download = name;
  a.click();
}

function NodePanel({ repoId, node, onClose, onExpand, onCollapse, onChain }: {
  repoId: string; node: GraphNode; onClose: () => void;
  onExpand: (dir: "in" | "out" | "both") => void; onCollapse: () => void; onChain: (dir: "in" | "out") => void;
}) {
  const [detail, setDetail] = useState<any>(null);
  useEffect(() => {
    setDetail(null);
    api.get<any>(`/api/repositories/${repoId}/graph/node/${node.id}`).then(setDetail).catch(() => setDetail({ incoming: [], outgoing: [] }));
  }, [repoId, node.id]);
  const p = node.props ?? {};
  const group = (edges: any[]) => edges.reduce((acc: Record<string, any[]>, e) => ((acc[e.type] ??= []).push(e), acc), {});
  const fileLink = node.file_path ? `/repos/${repoId}/files?path=${encodeURIComponent(node.file_path)}${p.start_line ? `&line=${p.start_line}&end=${p.end_line ?? p.start_line}` : ""}` : null;

  return (
    <aside className="flex w-80 shrink-0 flex-col border-l border-border bg-panel">
      <div className="flex items-start gap-2 border-b border-border p-3">
        <span className="mt-1 h-2.5 w-2.5 shrink-0 rounded-sm" style={{ background: KIND_STYLE[node.kind]?.color }} />
        <div className="min-w-0 flex-1">
          <div className="break-all font-mono text-[12.5px] font-medium">{p.qualified_name ?? node.name}</div>
          <div className="mt-0.5 text-[11px] text-muted">{node.kind}{node.file_path ? ` · ${node.file_path}${p.start_line ? `:${p.start_line}` : ""}` : ""}</div>
        </div>
        <button onClick={onClose} className="rounded p-1 text-muted hover:bg-panel-2" aria-label="Close"><X className="h-3.5 w-3.5" /></button>
      </div>
      <div className="flex-1 space-y-3 overflow-auto p-3 text-xs">
        {p.signature && <pre className="whitespace-pre-wrap rounded-md border border-border bg-panel-2/50 p-2 font-mono text-[11px]">{p.signature}</pre>}
        {p.doc && <p className="text-muted">{p.doc}</p>}
        <div className="flex flex-wrap gap-1">
          {p.route && <Badge variant="success">{(p.http_methods ?? []).join("|")} {p.route}</Badge>}
          {p.role && <Badge>{p.role}</Badge>}
          {p.language && <Badge variant="outline">{p.language}</Badge>}
          {p.partial && <Badge variant="warning">partial parse</Badge>}
        </div>
        <div className="grid grid-cols-2 gap-1.5">
          <Button size="sm" variant="secondary" onClick={() => onExpand("both")}><Expand /> Expand</Button>
          <Button size="sm" variant="secondary" onClick={onCollapse}><Shrink /> Collapse</Button>
          <Button size="sm" variant="secondary" onClick={() => onExpand("in")}><ArrowLeftRight /> Incoming</Button>
          <Button size="sm" variant="secondary" onClick={() => onExpand("out")}><ArrowLeftRight /> Outgoing</Button>
          <Button size="sm" variant="ghost" onClick={() => onChain("in")}><Route /> Upstream chain</Button>
          <Button size="sm" variant="ghost" onClick={() => onChain("out")}><Route /> Downstream chain</Button>
        </div>
        <div className="flex flex-wrap gap-1.5">
          {fileLink && <Button asChild size="sm" variant="outline"><Link to={fileLink}><FileCode2 /> Source</Link></Button>}
          <Button asChild size="sm" variant="outline"><Link to={`/repos/${repoId}/impact?node=${node.id}`}><Zap /> Impact</Link></Button>
          {["Function", "Method", "ApiEndpoint", "Test"].includes(node.kind) && <Button asChild size="sm" variant="outline"><Link to={`/repos/${repoId}/flow?entry=${node.id}`}><Waypoints /> Flow</Link></Button>}
        </div>
        {p.unresolved_calls?.length > 0 && (
          <div>
            <div className="mb-1 font-medium text-warning">Unresolved calls ({p.unresolved_calls.length})</div>
            <div className="flex flex-wrap gap-1">{p.unresolved_calls.map((c: string) => <code key={c} className="rounded bg-panel-2 px-1 font-mono text-[10.5px]">{c}</code>)}</div>
          </div>
        )}
        {!detail ? <Spinner /> : (["incoming", "outgoing"] as const).map((dir) => (
          <div key={dir}>
            <div className="mb-1 font-medium capitalize">{dir} ({detail[dir].length})</div>
            {Object.entries(group(detail[dir])).map(([type, list]) => (
              <div key={type} className="mb-1.5">
                <div className="text-[10.5px] uppercase tracking-wide" style={{ color: EDGE_STYLE[type]?.color }}>{type} · {(list as any[]).length}</div>
                {(list as any[]).slice(0, 25).map((e) => (
                  <div key={e.id} className="flex items-center gap-1.5 py-0.5">
                    <span className="truncate font-mono text-[11px]">{e.node.qualified_name ?? e.node.name}</span>
                    {e.resolution && e.resolution !== "exact" && <Badge variant={e.resolution === "heuristic" ? "warning" : "outline"} className="px-1 text-[9.5px]">{e.resolution}</Badge>}
                    {e.line && <span className="ml-auto shrink-0 text-[10px] text-muted">:{e.line}</span>}
                  </div>
                ))}
              </div>
            ))}
          </div>
        ))}
      </div>
    </aside>
  );
}

export default function GraphExplorer() {
  const repo = useRepo();
  const navigate = useNavigate();
  const [params, setParams] = useSearchParams();
  const view = params.get("view") ?? "overview";
  const [layout, setLayout] = useState<LayoutName>(view === "modules" || view === "api" || view === "classes" ? "dagre" : "cose");
  const [kinds, setKinds] = useState<string[]>(["Function", "Method", "Class", "ApiEndpoint"]);
  const [edgeTypes, setEdgeTypes] = useState<string[]>(["CALLS", "HANDLES", "EXTENDS"]);
  const [limit, setLimit] = useState(300);
  const [labels, setLabels] = useState(false);
  const [graph, setGraph] = useState<SubGraph>({ nodes: [], edges: [] });
  const [expandedFrom, setExpandedFrom] = useState<Record<string, string[]>>({});
  const [selected, setSelected] = useState<GraphNode | null>(null);
  const [pathFrom, setPathFrom] = useState<PickedNode | null>(null);
  const [pathTo, setPathTo] = useState<PickedNode | null>(null);
  const [full, setFull] = useState(false);
  const ref = useRef<CodeGraphHandle>(null);
  const opts = view === "custom" ? { node_kinds: kinds, edge_types: edgeTypes, limit } : { limit };
  const { data, isFetching, error } = useGraph(repo.id, view, opts);

  useEffect(() => {
    if (data) {
      setGraph({ nodes: data.nodes, edges: data.edges, truncated: data.truncated, total_matching_nodes: data.total_matching_nodes });
      setExpandedFrom({});
      setSelected(null);
    }
  }, [data]);

  const merge = (sub: SubGraph, fromId?: string) => {
    setGraph((g) => {
      const nodes = new Map(g.nodes.map((n) => [n.id, n]));
      const added: string[] = [];
      sub.nodes.forEach((n) => {
        if (!nodes.has(n.id)) added.push(n.id);
        nodes.set(n.id, n);
      });
      if (fromId) setExpandedFrom((e) => ({ ...e, [fromId]: [...(e[fromId] ?? []), ...added] }));
      const edges = new Map(g.edges.map((e) => [e.id, e]));
      sub.edges.forEach((e) => edges.set(e.id, e));
      return { ...g, nodes: [...nodes.values()], edges: [...edges.values()] };
    });
  };

  const expand = async (node: GraphNode, direction: "in" | "out" | "both") => {
    const edgeFilter = view === "custom" ? edgeTypes : undefined;
    const sub = await api.get<SubGraph>(`/api/repositories/${repo.id}/graph/neighbors`, {
      node_id: [node.id], direction, depth: 1, limit: 80, edge_types: edgeFilter?.filter((t) => !["DEFINES", "CONTAINS"].includes(t)),
    });
    merge({ nodes: sub.nodes.filter((n) => !["Directory", "Repository"].includes(n.kind)), edges: sub.edges.filter((e) => e.type !== "CONTAINS") }, node.id);
    if (sub.truncated) toast.message("Neighbourhood truncated to 80 nodes");
  };

  const collapse = (node: GraphNode) => {
    const remove = new Set(expandedFrom[node.id] ?? []);
    if (!remove.size) return toast.message("Nothing was expanded from this node");
    setGraph((g) => ({ ...g, nodes: g.nodes.filter((n) => !remove.has(n.id)), edges: g.edges.filter((e) => !remove.has(e.source) && !remove.has(e.target)) }));
    setExpandedFrom((e) => ({ ...e, [node.id]: [] }));
  };

  const chain = async (node: GraphNode, direction: "in" | "out") => {
    const sub = await api.get<SubGraph>(`/api/repositories/${repo.id}/graph/neighbors`, {
      node_id: [node.id], direction, depth: 4, limit: 150, edge_types: ["CALLS", "IMPORTS", "HANDLES", "REFERENCES", "EXTENDS", "IMPLEMENTS", "READS_FROM", "WRITES_TO"],
    });
    merge(sub);
    setTimeout(() => ref.current?.highlight(sub.nodes.map((n) => n.id), sub.edges.map((e) => e.id)), 50);
  };

  const addNode = async (n: PickedNode) => {
    merge({ nodes: [n as GraphNode], edges: [] });
    await expand(n as GraphNode, "both");
    setSelected(n as GraphNode);
    setTimeout(() => ref.current?.focus(n.id), 80);
  };

  const findPath = async () => {
    if (!pathFrom || !pathTo) return;
    const res = await api.get<any>(`/api/repositories/${repo.id}/graph/path`, { source: pathFrom.id, target: pathTo.id });
    if (!res.found) return toast.error("No path found between these symbols");
    merge(res);
    setTimeout(() => ref.current?.highlight(res.nodes.map((n: GraphNode) => n.id), res.edges.map((e: GraphEdge) => e.id)), 60);
    toast.success(`Path of length ${res.length}`);
  };

  const presentKinds = useMemo(() => [...new Set(graph.nodes.map((n) => n.kind))], [graph.nodes]);
  const presentEdges = useMemo(() => [...new Set(graph.edges.map((e) => e.type))], [graph.edges]);
  const toggle = (list: string[], set: (v: string[]) => void, v: string) => set(list.includes(v) ? list.filter((x) => x !== v) : [...list, v]);

  return (
    <div className={cn("flex h-full min-h-0 flex-col overflow-hidden", full && "fixed inset-0 z-40 bg-background")}>
      <div className="flex flex-wrap items-center gap-2 border-b border-border px-3 py-2">
        <Select value={view} onValueChange={(v) => setParams({ view: v })} options={VIEWS} className="w-52" />
        <Select value={layout} onValueChange={(v) => setLayout(v as LayoutName)} className="w-36"
          options={[{ value: "cose", label: "Force layout" }, { value: "dagre", label: "Hierarchical" }, { value: "concentric", label: "Concentric" }, { value: "breadthfirst", label: "Tree" }, { value: "circle", label: "Circle" }]} />
        <Select value={String(limit)} onValueChange={(v) => setLimit(Number(v))} className="w-28" options={[100, 300, 600, 1200].map((n) => ({ value: String(n), label: `${n} nodes` }))} />
        <SymbolPicker repoId={repo.id} onPick={addNode} className="w-72" placeholder="Find & add a symbol…" />
        <label className="flex items-center gap-1.5 text-xs text-muted"><Switch checked={labels} onCheckedChange={setLabels} /> Edge labels</label>
        <div className="ml-auto flex items-center gap-1">
          {isFetching && <Spinner />}
          <Tooltip content="Zoom in"><Button size="icon-sm" variant="ghost" onClick={() => ref.current?.zoom(1.25)}><ZoomIn /></Button></Tooltip>
          <Tooltip content="Zoom out"><Button size="icon-sm" variant="ghost" onClick={() => ref.current?.zoom(0.8)}><ZoomOut /></Button></Tooltip>
          <Tooltip content="Fit"><Button size="icon-sm" variant="ghost" onClick={() => { ref.current?.clearHighlight(); ref.current?.fit(); }}><ArrowDownToLine /></Button></Tooltip>
          <Tooltip content="Export PNG"><Button size="icon-sm" variant="ghost" onClick={() => { const png = ref.current?.exportPng(); if (png) download(`${repo.name}-${view}.png`, png); }}><Download /></Button></Tooltip>
          <Tooltip content="Export SVG"><Button size="sm" variant="ghost" onClick={() => { const svg = ref.current?.exportSvg(); if (svg) download(`${repo.name}-${view}.svg`, URL.createObjectURL(new Blob([svg], { type: "image/svg+xml" }))); }}>SVG</Button></Tooltip>
          <Tooltip content={full ? "Exit full screen" : "Full screen"}><Button size="icon-sm" variant="ghost" onClick={() => setFull(!full)}>{full ? <Minimize2 /> : <Maximize2 />}</Button></Tooltip>
        </div>
      </div>
      {view === "custom" && (
        <div className="space-y-1.5 border-b border-border px-3 py-2">
          <div className="flex flex-wrap items-center gap-1"><span className="mr-1 text-[11px] text-muted">Nodes</span>
            {ALL_KINDS.map((k) => (
              <button key={k} onClick={() => toggle(kinds, setKinds, k)} className={cn("rounded border px-1.5 py-0.5 text-[11px]", kinds.includes(k) ? "border-accent/40 bg-accent/10 text-foreground" : "border-border text-muted")}>
                <span className="mr-1 inline-block h-2 w-2 rounded-sm" style={{ background: KIND_STYLE[k]?.color }} />{k}
              </button>
            ))}
          </div>
          <div className="flex flex-wrap items-center gap-1"><span className="mr-1 text-[11px] text-muted">Edges</span>
            {ALL_EDGES.map((t) => (
              <button key={t} onClick={() => toggle(edgeTypes, setEdgeTypes, t)} className={cn("rounded border px-1.5 py-0.5 text-[11px]", edgeTypes.includes(t) ? "border-accent/40 bg-accent/10 text-foreground" : "border-border text-muted")}>{t}</button>
            ))}
          </div>
        </div>
      )}
      <div className="flex min-h-0 flex-1 overflow-hidden">
        <div className="relative min-h-0 min-w-0 flex-1 overflow-hidden">
          {error && <div className="absolute left-3 top-3 z-10 text-xs text-danger">{(error as Error).message}</div>}
          <CodeGraph
            ref={ref}
            nodes={graph.nodes}
            edges={graph.edges}
            layout={layout}
            edgeLabels={labels}
            onSelect={(n) => { setSelected(n); if (!n) ref.current?.clearHighlight(); }}
            onOpen={(n) => n.file_path && navigate(`/repos/${repo.id}/files?path=${encodeURIComponent(n.file_path)}${n.props?.start_line ? `&line=${n.props.start_line}` : ""}`)}
          />
          <div className="pointer-events-none absolute left-3 top-3 space-y-2">
            <div className="pointer-events-auto rounded-md border border-border bg-panel/90 px-2.5 py-1.5">
              <GraphLegend kinds={presentKinds} edgeTypes={presentEdges} />
            </div>
            <div className="text-[11px] text-muted">
              {graph.nodes.length} nodes · {graph.edges.length} edges
              {graph.truncated && <> · showing top {graph.nodes.length} of {graph.total_matching_nodes} by degree — search or expand to explore further</>}
            </div>
          </div>
          <div className="absolute bottom-3 left-3 flex items-center gap-1.5 rounded-md border border-border bg-panel/95 p-1.5">
            <Route className="ml-1 h-3.5 w-3.5 text-muted" />
            <SymbolPicker repoId={repo.id} onPick={setPathFrom} className="w-44" placeholder={pathFrom ? pathFrom.name : "Path from…"} />
            <SymbolPicker repoId={repo.id} onPick={setPathTo} className="w-44" placeholder={pathTo ? pathTo.name : "…to"} />
            <Button size="sm" variant="secondary" disabled={!pathFrom || !pathTo} onClick={findPath}>Highlight path</Button>
          </div>
          {!graph.nodes.length && !isFetching && (
            <div className="absolute inset-0 flex items-center justify-center text-xs text-muted">No nodes for this view. Try another view or the custom filters.</div>
          )}
        </div>
        {selected && (
          <NodePanel repoId={repo.id} node={selected} onClose={() => setSelected(null)}
            onExpand={(d) => expand(selected, d)} onCollapse={() => collapse(selected)} onChain={(d) => chain(selected, d)} />
        )}
      </div>
    </div>
  );
}
